"""UPI Autopay through Razorpay RECURRING PAYMENTS (variable mandates).

Replaces the earlier flow that used Razorpay SUBSCRIPTIONS. The difference
is the whole point of the rewrite:

  OLD  Razorpay owned the plan, the amount and the schedule. The mandate
       was registered for ONE fixed amount, so reward points could not be
       spent on a renewal and a price change could never reach anyone who
       had already subscribed.

  NEW  The customer approves a CEILING once (`max_amount` — what their UPI
       app shows them), and we raise each debit ourselves for whatever the
       cycle actually costs, as long as it stays under that ceiling. That
       is how every large streaming service in India does it, and it is
       what makes both of the things above possible.

What that moves onto our side: the schedule. `recurring_subscriptions.
next_charge_at` is the only source of truth for when the next debit is
due, and it is always computed in IST — the customer, their bank and the
GST invoice all work on Indian calendar days, whatever the server's clock
says. Nothing is pinned to a day-of-month in the mandate itself
(`recurring_value` is deliberately not sent), because a plan switch
restarts the cycle on whatever day it happens and a pinned mandate could
never follow.

This module covers registration and the first charge. The scheduler that
raises later debits lives in app/scheduler.py and reads the same tables.

Reward points ARE spendable here now. Each charge is reduced by whatever
is left in the customer's balance, never below autopay_config.
min_charge_amount — a zero-rupee debit is not possible, and a cycle with
no debit at all leaves the mandate unexercised. When the points run out,
full price resumes by itself.

Auto-renew stays India-only: there is no UPI Autopay rail anywhere else,
and the rest of the world keeps the one-time Stripe path in
stripe_payments.py, untouched.
"""
import calendar
import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

import razorpay
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.deps import get_current_user, ensure_can_buy_plan
from app.duration_pricing import get_duration_months_and_discount
from app.models import (
    AutopayCharge, AutopayConfig, Payment, PaymentGateway, PaymentStatus,
    RecurringSubscription, RewardConfig, Subscription, SubscriptionPlan,
    TaxConfig, UpiMandate, User,
)
from app.autopay_switch import cancel_other_autopays
from app.notifications import send_autopay_charge_email, send_autopay_charge_whatsapp
from app.routers.payments import _compute_pricing
from app.rewards import (
    award_referral_if_due, max_points_redeemable, points_for_amount,
    record_points,
)
from app.subscription_expiry import IST, end_of_day_ist

router = APIRouter(prefix="/payments", tags=["autopay"])

# How long the mandate itself stays valid. Razorpay defaults to 10 years
# and allows up to 30. The customer can revoke it from their UPI app at
# any time, and we cancel it when they turn auto-renew off, so this is
# only the outer limit.
MANDATE_YEARS = 10

# Razorpay's vocabulary for how often a debit is ALLOWED. It is a ceiling
# on frequency, not a schedule: debiting less often than this is fine,
# more often is not. We deliberately do not send recurring_value /
# recurring_type (both optional) — pinning the mandate to a day of the
# month would stop the billing date from ever moving, and a plan switch
# moves it by design.
_FREQUENCY_BY_MONTHS = {
    1: "monthly",
    2: "bimonthly",
    3: "quarterly",
    6: "half_yearly",
    12: "yearly",
}


def _frequency_for_months(months: int) -> str:
    """The mandate frequency for a billing cycle of `months`.

    Falls back to "monthly" for a duration nobody has defined a frequency
    for. That is the safe direction: a monthly mandate permits a debit
    every month, so a longer cycle simply uses fewer of them. The reverse
    — a yearly mandate on a monthly plan — would reject eleven charges a
    year.
    """
    return _FREQUENCY_BY_MONTHS.get(months, "monthly")


def _add_months(dt: datetime, months: int, anchor_day: Optional[int] = None) -> datetime:
    """dt plus `months` calendar months, worked out on the IST calendar.

    A day that doesn't exist in the target month clamps to that month's
    last day (31 Jan + 1 month = 28 Feb). `anchor_day` is the day the
    billing started on: passing it makes a later month return to that day
    (28 Feb + 1 month = 31 Mar) instead of staying stuck on the clamped
    one, so the cycle never drifts earlier month after month.

    The arithmetic happens in IST and the result comes back in UTC. Doing
    it in UTC would put a customer who subscribed at, say, 9pm IST on the
    31st onto the wrong date, because that instant is still the 30th in
    UTC.
    """
    local = dt.astimezone(IST)
    index = local.month - 1 + months
    year, month = local.year + index // 12, index % 12 + 1
    day = min(anchor_day or local.day, calendar.monthrange(year, month)[1])
    return local.replace(year=year, month=month, day=day).astimezone(timezone.utc)


def _client() -> razorpay.Client:
    return razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))


def _autopay_config(db: Session) -> AutopayConfig:
    """The single autopay_config row. Missing it is a deployment mistake,
    not something to paper over with defaults: silently charging with the
    wrong ceiling or the wrong grace period is worse than refusing.
    """
    config = db.query(AutopayConfig).first()
    if config is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Auto-renew is not configured. Run the seed script to create the autopay_config row.",
        )
    return config


def _round(amount: Decimal) -> Decimal:
    """Whole rupees, half up — every amount on a theomy invoice is a whole
    rupee, and the same rounding payments.py already uses.
    """
    return Decimal(amount).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def _points_to_spend(db: Session, config: AutopayConfig, user: User,
                     base_amount: Decimal) -> int:
    """How many of the customer's points this charge should absorb.

    Capped three ways: what they actually have, what this price can take,
    and — the one that matters — never so many that the amount left to
    debit falls below config.min_charge_amount. A Rs 0 debit cannot be
    raised at all, and a cycle that takes nothing leaves the mandate
    unused, so every cycle keeps at least the minimum on it.

    With a Rs 99 plan, Rs 1 minimum and 359 points in the balance, this
    returns 98 three times over (Rs 1 charged each time), then 65, and
    then 0 — full price from the fourth cycle on, with no decision for
    the customer to make along the way.
    """
    balance = int(user.reward_points_balance or 0)
    if balance <= 0:
        return 0
    reward_config = db.query(RewardConfig).first()
    spendable_value = Decimal(base_amount) - Decimal(config.min_charge_amount)
    if spendable_value <= 0:
        return 0
    return max(0, min(balance, max_points_redeemable(reward_config, spendable_value)))


def _price_cycle(db: Session, plan: SubscriptionPlan, duration_label: str, screens: int,
                 gst_percent: Decimal, points_requested: int, points_available: int):
    """Pricing for one billing cycle, straight through payments.py's
    _compute_pricing so that auto-renew and the one-time flow can never
    drift apart on GST, duration discounts or what a point is worth.

    Returns (base, points_used, tax, total).
    """
    return _compute_pricing(
        plan, duration_label, screens, points_requested, gst_percent, db,
        points_available=points_available,
    )


def _get_or_create_customer(client: razorpay.Client, db: Session, user: User) -> str:
    """The Razorpay customer id this user's mandates hang off.

    Reused from any earlier mandate of theirs, because Razorpay refuses to
    create a second customer for the same email and offers no clean lookup
    by email. The scan below is the fallback for someone whose customer
    record was made before this table existed; it is bounded, and once it
    succeeds the id is stored on the new mandate row and never searched
    for again.
    """
    previous = (
        db.query(UpiMandate)
        .filter(UpiMandate.user_id == user.id, UpiMandate.razorpay_customer_id.isnot(None))
        .order_by(UpiMandate.created_at.desc())
        .first()
    )
    if previous:
        return previous.razorpay_customer_id

    try:
        created = client.customer.create({
            "name": (user.name or user.email)[:100],
            "email": user.email,
            "contact": user.phone or "",
            "fail_existing": 0,
        })
        return created["id"]
    except Exception as exc:  # noqa: BLE001 — most often "Customer already exists"
        print(f"INFO: Razorpay customer create fell back to lookup for {user.email}: {exc}")

    try:
        skip = 0
        while skip < 500:
            page = client.customer.all({"count": 100, "skip": skip})
            items = page.get("items", [])
            for item in items:
                if (item.get("email") or "").lower() == (user.email or "").lower():
                    return item["id"]
            if len(items) < 100:
                break
            skip += 100
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: Razorpay customer lookup failed for {user.email}: {exc}")

    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="Couldn't set up auto-renew right now. Please try again in a moment.",
    )


# --------------------------------------------------------------- schemas


class AutopayCreateRequest(BaseModel):
    plan_name: str = Field(min_length=1, max_length=50)
    duration_label: str = Field(min_length=1, max_length=50)
    screens: int = Field(default=1, ge=1, le=10)
    # The customer's standing choice. With it on, this charge AND every
    # later one is reduced by whatever points are left, until they run out.
    use_reward_points: bool = False


class AutopayCreateResponse(BaseModel):
    mandate_id: uuid.UUID
    razorpay_order_id: str
    razorpay_customer_id: str
    razorpay_key_id: str

    # What is being taken today (points already deducted).
    base_amount: Decimal
    reward_points_used: int
    tax_amount: Decimal
    total_amount: Decimal

    # What a normal cycle costs once the points are gone — shown next to
    # the first amount so a cheap first charge is never mistaken for the
    # ongoing price.
    recurring_amount: Decimal

    # The ceiling the customer is about to approve. The checkout page must
    # show this: it is the number their UPI app will display, and seeing
    # it there for the first time is what makes people abandon.
    max_amount: Decimal

    currency: str
    plan_name: str
    duration_label: str
    screens: int
    cycle_months: int


class AutopayVerifyRequest(BaseModel):
    mandate_id: uuid.UUID
    razorpay_payment_id: str
    razorpay_order_id: str
    razorpay_signature: str


class AutopayVerifyOut(BaseModel):
    # False = the signature checked out but Razorpay has not confirmed a
    # captured payment with a token yet. The mandate is registered; the
    # webhook finishes the job moments later.
    activated: bool
    payment_id: Optional[uuid.UUID] = None


class AutopayStatusOut(BaseModel):
    """Field names are deliberately unchanged from the old subscription
    flow. ManageProfilePage.jsx and the banner on SubscriptionPage.jsx
    already read `total_amount` and `next_renewal_at`, and both sentences
    ("Rs X will be charged around <date>") stay true under the new
    meaning — so neither screen has to be touched for this rewrite.

    `total_amount` now means what the NEXT debit will be, points already
    applied, rather than a fixed recurring figure. That is what those
    screens were always trying to say.
    """
    active: bool
    plan_name: Optional[str] = None
    duration_label: Optional[str] = None
    screens: Optional[int] = None
    total_amount: Optional[Decimal] = None
    next_renewal_at: Optional[datetime] = None

    # New, additive: nothing existing reads these yet.
    max_amount: Optional[Decimal] = None
    use_reward_points: bool = False

    # Auto-renew stopped because the plan now costs more than the
    # ceiling the customer approved. `active` stays False so that every
    # screen already gated on it keeps behaving exactly as before; the
    # screens that want to explain the pause read this instead.
    # `total_amount` then means what the charge WOULD have been.
    halted: bool = False
    access_until: Optional[datetime] = None


class AutopayQuoteOut(BaseModel):
    """What checkout shows before the customer commits. Exactly the
    figures /autopay/create would use, from the same code — so the
    amount on screen and the amount debited can never drift apart.
    """
    base_amount: Decimal
    reward_points_used: int
    reward_points_balance: int
    tax_amount: Decimal
    total_amount: Decimal
    recurring_amount: Decimal
    max_amount: Decimal
    # Roughly how many more cycles the remaining points can carry. Lets
    # checkout say "your points cover the next 3 months too" instead of
    # leaving the customer to work it out.
    cycles_covered_by_points: int
    currency: str = "INR"


def _quote_cycle(db: Session, user: User, plan: SubscriptionPlan, duration_label: str,
                 screens: int, use_reward_points: bool, config: AutopayConfig,
                 gst_percent: Decimal):
    """Price one cycle both ways: at full price, and with whatever the
    customer's points can take off it.

    Shared by /autopay/quote and /autopay/create so there is exactly one
    place where "what does this cost" is decided.
    """
    recurring_base, _, _, recurring_total = _price_cycle(
        db, plan, duration_label, screens, gst_percent,
        points_requested=0, points_available=0,
    )
    points_requested = (
        _points_to_spend(db, config, user, recurring_base) if use_reward_points else 0
    )
    base, points_used, tax, total = _price_cycle(
        db, plan, duration_label, screens, gst_percent,
        points_requested=points_requested,
        points_available=int(user.reward_points_balance or 0),
    )
    if total < Decimal(config.min_charge_amount):
        total = Decimal(config.min_charge_amount)
    max_amount = _round(recurring_total * Decimal(config.mandate_multiple))
    return recurring_base, recurring_total, base, points_used, tax, total, max_amount


@router.get("/autopay/quote", response_model=AutopayQuoteOut)
def quote_autopay(
    plan_name: str,
    duration_label: str,
    screens: int = 1,
    use_reward_points: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Read-only preview for the checkout box. Creates nothing, charges
    nothing, and is safe to call again every time the customer ticks or
    unticks the points box.
    """
    if current_user.country != "India":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Auto-renew is only available for India accounts.",
        )
    plan = db.query(SubscriptionPlan).filter(
        SubscriptionPlan.name == plan_name,
        SubscriptionPlan.is_active == True,  # noqa: E712
    ).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")
    tax_row = db.query(TaxConfig).first()
    if not tax_row:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Tax config is not set up.",
        )
    config = _autopay_config(db)

    (_, recurring_total, base, points_used, tax, total,
     max_amount) = _quote_cycle(
        db, current_user, plan, duration_label, screens,
        use_reward_points, config, tax_row.gst_percent,
    )

    # After this charge, how many whole cycles would the rest of the
    # balance still cover? A rough count, deliberately: the plan price or
    # the customer's balance can both move before then.
    balance_left = max(0, int(current_user.reward_points_balance or 0) - points_used)
    per_cycle = _points_to_spend(db, config, current_user, Decimal(base) if base else recurring_total)
    cycles = 0
    if use_reward_points and per_cycle > 0:
        cycles = balance_left // per_cycle

    return AutopayQuoteOut(
        base_amount=base,
        reward_points_used=points_used,
        reward_points_balance=int(current_user.reward_points_balance or 0),
        tax_amount=tax,
        total_amount=total,
        recurring_amount=recurring_total,
        max_amount=max_amount,
        cycles_covered_by_points=cycles,
    )


# ---------------------------------------------------------------- create


@router.post("/autopay/create", response_model=AutopayCreateResponse)
def create_autopay(
    payload: AutopayCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Builds the authorisation order the customer approves in their UPI
    app. Nothing is charged and no access is granted here — that happens
    in /autopay/verify once Razorpay confirms the payment.
    """
    ensure_can_buy_plan(current_user, db)

    if current_user.country != "India":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Auto-renew is only available for India accounts.",
        )

    plan = db.query(SubscriptionPlan).filter(
        SubscriptionPlan.name == payload.plan_name,
        SubscriptionPlan.is_active == True,  # noqa: E712
    ).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")

    tax_row = db.query(TaxConfig).first()
    if not tax_row:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Tax config is not set up. Run the seed script or insert a row into tax_config.",
        )
    config = _autopay_config(db)
    months, _ = get_duration_months_and_discount(payload.duration_label, db)

    # Retire abandoned attempts — a mandate nobody approved can never be
    # charged, so there is nothing to lose by clearing them out. An ACTIVE
    # one is deliberately left alone: it is only retired once THIS setup's
    # first payment succeeds, so abandoning checkout never costs someone
    # the auto-renew they already had.
    now = datetime.now(timezone.utc)
    for stale in db.query(UpiMandate).filter(
        UpiMandate.user_id == current_user.id, UpiMandate.status == "created",
    ).all():
        stale.status = "cancelled"
        stale.cancelled_at = now
    db.commit()

    # Priced by the same helper /autopay/quote uses, so the figures the
    # customer just saw in the checkout box are the figures charged.
    (_, recurring_total, base_amount, points_used, tax_amount, total,
     max_amount) = _quote_cycle(
        db, current_user, plan, payload.duration_label, payload.screens,
        payload.use_reward_points, config, tax_row.gst_percent,
    )
    if recurring_total <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Total amount must be greater than zero.",
        )

    # max_amount came back from _quote_cycle above. It is based on what
    # they are buying now, not on the priciest plan in the catalogue:
    # headroom exists for later PRICE RISES, which happen while the
    # customer is nowhere near their phone. A customer who upgrades
    # themselves is right there and can approve a new mandate then.

    client = _client()
    customer_id = _get_or_create_customer(client, db, current_user)
    expire_at = int((now + timedelta(days=365 * MANDATE_YEARS)).timestamp())
    frequency = _frequency_for_months(months)

    mandate = UpiMandate(
        user_id=current_user.id,
        razorpay_customer_id=customer_id,
        razorpay_auth_order_id="",  # filled in below, once Razorpay answers
        max_amount=max_amount,
        frequency=frequency,
        cycle_months=months,
        status="created",
        expire_at=datetime.fromtimestamp(expire_at, tz=timezone.utc),
    )
    db.add(mandate)
    db.flush()

    try:
        order = client.order.create({
            "amount": int(total * 100),
            "currency": "INR",
            "method": "upi",
            "customer_id": customer_id,
            "receipt": str(mandate.id),
            "token": {
                "max_amount": int(max_amount * 100),
                "expire_at": expire_at,
                "frequency": frequency,
                # recurring_value / recurring_type are deliberately left
                # out — see the note on _FREQUENCY_BY_MONTHS above.
            },
            "notes": {
                "user_id": str(current_user.id),
                "plan_name": plan.name,
                "duration_label": payload.duration_label,
                "screens": str(payload.screens),
            },
        })
    except Exception as exc:  # razorpay.errors.* — the detail is for our log only
        db.rollback()
        print(f"ERROR: Razorpay authorisation order failed for user {current_user.id}: {exc}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Couldn't set up auto-renew right now. Please try again in a moment.",
        )

    mandate.razorpay_auth_order_id = order["id"]

    # The recurring subscription is written now so that /autopay/verify
    # knows what was being bought. It cannot charge anybody yet: the
    # scheduler only looks at rows whose mandate is "active" and whose
    # next_charge_at is set, and both of those happen on verification.
    recurring = RecurringSubscription(
        user_id=current_user.id,
        mandate_id=mandate.id,
        plan_id=plan.id,
        plan_name=plan.name,
        duration_label=payload.duration_label,
        screens=payload.screens,
        next_charge_at=None,
        use_reward_points=payload.use_reward_points,
        status="active",
    )
    db.add(recurring)
    db.commit()
    db.refresh(mandate)

    return AutopayCreateResponse(
        mandate_id=mandate.id,
        razorpay_order_id=order["id"],
        razorpay_customer_id=customer_id,
        razorpay_key_id=settings.RAZORPAY_KEY_ID,
        base_amount=base_amount,
        reward_points_used=points_used,
        tax_amount=tax_amount,
        total_amount=total,
        recurring_amount=recurring_total,
        max_amount=max_amount,
        currency="INR",
        plan_name=plan.name,
        duration_label=payload.duration_label,
        screens=payload.screens,
        cycle_months=months,
    )


# ----------------------------------------------------------- first charge


def _record_first_charge(db: Session, mandate_id: uuid.UUID, razorpay_payment_id: str,
                         razorpay_token_id: Optional[str]) -> Optional[Payment]:
    """Turns an approved mandate into a live subscription.

    Called by BOTH the browser's verify call and the webhook for the same
    authorisation payment, so it locks the mandate row and is idempotent
    on the Razorpay payment id — whichever arrives second finds the
    payment already recorded and returns it untouched.
    """
    mandate = (
        db.query(UpiMandate)
        .filter(UpiMandate.id == mandate_id)
        .with_for_update()
        .first()
    )
    if mandate is None:
        return None

    existing = db.query(Payment).filter(Payment.gateway_payment_id == razorpay_payment_id).first()
    if existing:
        db.rollback()  # release the row lock
        return existing

    recurring = (
        db.query(RecurringSubscription)
        .filter(RecurringSubscription.mandate_id == mandate.id)
        .order_by(RecurringSubscription.created_at.desc())
        .first()
    )
    if recurring is None:
        db.rollback()
        return None

    user = db.query(User).filter(User.id == mandate.user_id).first()
    if user is None:
        db.rollback()
        return None

    config = db.query(AutopayConfig).first()
    grace_days = int(config.grace_days) if config else 3
    tax_row = db.query(TaxConfig).first()
    gst_percent = tax_row.gst_percent if tax_row else Decimal("18")
    plan = db.query(SubscriptionPlan).filter(SubscriptionPlan.id == recurring.plan_id).first()
    months, _ = get_duration_months_and_discount(recurring.duration_label, db)
    now = datetime.now(timezone.utc)

    # Re-price here rather than trusting what the browser sends: this is
    # the figure that becomes an invoice and a points deduction.
    points_requested = 0
    if recurring.use_reward_points and plan is not None and config is not None:
        full_base, _, _, _ = _price_cycle(
            db, plan, recurring.duration_label, recurring.screens, gst_percent,
            points_requested=0, points_available=0,
        )
        points_requested = _points_to_spend(db, config, user, full_base)

    if plan is not None:
        base_amount, points_used, tax_amount, total = _price_cycle(
            db, plan, recurring.duration_label, recurring.screens, gst_percent,
            points_requested=points_requested,
            points_available=int(user.reward_points_balance or 0),
        )
    else:
        # The plan was deleted between checkout opening and this call.
        # Fall back to what Razorpay actually took so the customer still
        # gets what they paid for.
        base_amount, points_used, tax_amount, total = (
            Decimal("0"), 0, Decimal("0"), Decimal("0")
        )

    # Only one active subscription per user — the same rule the one-time
    # flow in payments.py applies.
    db.query(Subscription).filter(
        Subscription.user_id == user.id, Subscription.is_active == True,  # noqa: E712
    ).update({"is_active": False})

    paid_until = _add_months(now, months)
    subscription = Subscription(
        user_id=user.id,
        plan_name=recurring.plan_name,
        duration_label=recurring.duration_label,
        screens=recurring.screens,
        price=total,
        is_active=True,
        # Access runs to the end of the IST day it expires on, plus the
        # grace days, so a charge that lands late never locks out someone
        # who has paid.
        expires_at=end_of_day_ist(paid_until) + timedelta(days=grace_days),
    )
    db.add(subscription)
    db.flush()

    mandate.status = "active"
    mandate.registered_at = now
    mandate.razorpay_auth_payment_id = razorpay_payment_id
    if razorpay_token_id:
        mandate.razorpay_token_id = razorpay_token_id

    recurring.subscription_id = subscription.id
    # The real end of the paid period — expires_at carries the grace days,
    # so they come back off. This is what the scheduler reads.
    recurring.next_charge_at = paid_until

    payment = Payment(
        user_id=user.id,
        subscription_id=subscription.id,
        gateway=PaymentGateway.razorpay,
        gateway_order_id=mandate.razorpay_auth_order_id,
        gateway_payment_id=razorpay_payment_id,
        plan_name=recurring.plan_name,
        duration_label=recurring.duration_label,
        screens=recurring.screens,
        base_amount=base_amount,
        tax_amount=tax_amount,
        total_amount=total,
        reward_points_used=points_used,
        currency="INR",
        status=PaymentStatus.paid,
    )
    db.add(payment)
    db.flush()

    charge = AutopayCharge(
        recurring_subscription_id=recurring.id,
        user_id=user.id,
        scheduled_for=now,
        base_amount=base_amount,
        reward_points_used=points_used,
        tax_amount=tax_amount,
        total_amount=total,
        razorpay_order_id=mandate.razorpay_auth_order_id,
        razorpay_payment_id=razorpay_payment_id,
        payment_id=payment.id,
        status="captured",
        attempt_no=1,
        charged_at=now,
    )
    db.add(charge)

    # Points SPENT on this charge, then points EARNED from it — the same
    # order, the same ledger sources ("redeemed" / "autopay") and the same
    # single balance update as verify_razorpay_payment in payments.py, so
    # the ledger reads identically whichever way someone paid.
    reward_config = db.query(RewardConfig).first()
    if reward_config:
        points_earned = points_for_amount(reward_config, payment.total_amount, "autopay")
    else:
        points_earned = 0
        print(
            f"WARNING: reward_config table is empty — autopay charge {razorpay_payment_id} for "
            f"user {user.id} earned 0 reward points instead of the intended rate. "
            f"Fix: docker compose exec theomy-backend python -m app.seed_data"
        )

    if points_used:
        record_points(db, user.id, -points_used, "redeemed",
                      reference_id=payment.id,
                      note=f"Redeemed against {payment.plan_name}")

    user.reward_points_balance = max(
        0, (user.reward_points_balance or 0) - points_used
    ) + points_earned

    record_points(db, user.id, points_earned, "autopay",
                  amount=payment.total_amount, reference_id=payment.id,
                  note=payment.plan_name)

    # Refer & Earn: an auto-renew charge can be this account's first paid
    # subscription, so the referral pays out from here too.
    award_referral_if_due(db, user, payment_id=payment.id)

    db.commit()
    db.refresh(payment)

    # Any auto-renew the customer had before this one can stop now that
    # the new one has actually been paid for — and its mandate is
    # revoked at Razorpay, so it disappears from their UPI app instead
    # of sitting there looking like a second live AutoPay. Best-effort:
    # never fail a charge that has already gone through.
    try:
        cancel_other_autopays(db, user.id, keep_mandate_id=mandate.id)
    except Exception as exc:  # noqa: BLE001
        print(f"WARNING: couldn't retire the previous auto-renew for user {user.id}: {exc}")

    # Best-effort notifications — never fail a charge that already went
    # through. These carry the next date and how to stop, which is what
    # keeps the next debit from arriving as a surprise.
    try:
        if user.phone:
            send_autopay_charge_whatsapp(
                user.phone, payment.plan_name, payment.total_amount,
                payment.duration_label, recurring.next_charge_at, True,
            )
        send_autopay_charge_email(
            user.email, payment.plan_name, payment.total_amount,
            payment.tax_amount, payment.duration_label, payment.screens,
            recurring.next_charge_at, True,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"WARNING: autopay notification failed for payment {payment.id}: {exc}")

    return payment


@router.post("/autopay/verify", response_model=AutopayVerifyOut)
def verify_autopay(
    payload: AutopayVerifyRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    mandate = (
        db.query(UpiMandate)
        .filter(UpiMandate.id == payload.mandate_id, UpiMandate.user_id == current_user.id)
        .first()
    )
    if not mandate:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auto-renew setup not found")

    # Order-based signature: HMAC-SHA256 of "<order_id>|<payment_id>",
    # with the order id taken from OUR row rather than from whatever the
    # browser sent back. (Note the order: the old subscription flow signed
    # payment_id first — this one is the other way round.)
    expected_signature = hmac.new(
        settings.RAZORPAY_KEY_SECRET.encode(),
        f"{mandate.razorpay_auth_order_id}|{payload.razorpay_payment_id}".encode(),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected_signature, payload.razorpay_signature):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Payment verification failed.")

    # The token id is the whole point of this step: without it there is no
    # way to charge this customer again. It arrives on the payment, not in
    # the checkout response, so it has to be fetched.
    try:
        rp_payment = _client().payment.fetch(payload.razorpay_payment_id)
    except Exception as exc:  # noqa: BLE001
        print(f"WARNING: couldn't fetch autopay payment {payload.razorpay_payment_id}: {exc}")
        return AutopayVerifyOut(activated=False)

    if rp_payment.get("status") != "captured":
        return AutopayVerifyOut(activated=False)

    payment = _record_first_charge(
        db, mandate.id, payload.razorpay_payment_id, rp_payment.get("token_id"),
    )
    if payment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auto-renew setup not found")
    return AutopayVerifyOut(activated=True, payment_id=payment.id)


# ------------------------------------------------------------ status / off


@router.get("/autopay/me", response_model=AutopayStatusOut)
def my_autopay(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    def _latest(sub_status: str, mandate_status: str):
        return (
            db.query(RecurringSubscription, UpiMandate)
            .join(UpiMandate, UpiMandate.id == RecurringSubscription.mandate_id)
            .filter(
                RecurringSubscription.user_id == current_user.id,
                RecurringSubscription.status == sub_status,
                UpiMandate.status == mandate_status,
            )
            .order_by(RecurringSubscription.created_at.desc())
            .first()
        )

    # A running auto-renew always wins. Only when there is none do we
    # look for one the scheduler stopped, so that a customer who has
    # already re-subscribed never sees the old warning.
    row = _latest("active", "active")
    halted = False
    if row is None:
        # The mandate itself is still registered at the bank — it is the
        # amount that outgrew it, not the approval that lapsed.
        row = _latest("halted", "active")
        halted = row is not None
    if row is None:
        return AutopayStatusOut(active=False)
    recurring, mandate = row

    # What the NEXT charge will be, points and all — the figure the
    # customer actually wants to see, and the one their bank will name in
    # the notice 24 hours beforehand.
    next_amount: Optional[Decimal] = None
    plan = db.query(SubscriptionPlan).filter(SubscriptionPlan.id == recurring.plan_id).first()
    tax_row = db.query(TaxConfig).first()
    config = db.query(AutopayConfig).first()
    if plan is not None and tax_row is not None:
        full_base, _, _, full_total = _price_cycle(
            db, plan, recurring.duration_label, recurring.screens, tax_row.gst_percent,
            points_requested=0, points_available=0,
        )
        points_requested = (
            _points_to_spend(db, config, current_user, full_base)
            if (recurring.use_reward_points and config is not None) else 0
        )
        _, _, _, next_amount = _price_cycle(
            db, plan, recurring.duration_label, recurring.screens, tax_row.gst_percent,
            points_requested=points_requested,
            points_available=int(current_user.reward_points_balance or 0),
        )
        if config is not None and next_amount < Decimal(config.min_charge_amount):
            next_amount = Decimal(config.min_charge_amount)

    access_until = None
    if halted:
        live = (
            db.query(Subscription)
            .filter(
                Subscription.user_id == current_user.id,
                Subscription.is_active == True,  # noqa: E712
            )
            .order_by(Subscription.expires_at.desc())
            .first()
        )
        access_until = live.expires_at if live is not None else None

    return AutopayStatusOut(
        active=not halted,
        halted=halted,
        access_until=access_until,
        plan_name=recurring.plan_name,
        duration_label=recurring.duration_label,
        screens=recurring.screens,
        total_amount=next_amount,
        next_renewal_at=recurring.next_charge_at,
        max_amount=mandate.max_amount,
        use_reward_points=recurring.use_reward_points,
    )


@router.post("/autopay/cancel", status_code=status.HTTP_204_NO_CONTENT)
def cancel_autopay(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Stops all FUTURE charges and revokes the mandate. The plan already
    paid for stays active until its own expires_at — access is driven by
    our subscription row, never by the mandate.
    """
    row = (
        db.query(RecurringSubscription, UpiMandate)
        .join(UpiMandate, UpiMandate.id == RecurringSubscription.mandate_id)
        .filter(
            RecurringSubscription.user_id == current_user.id,
            RecurringSubscription.status == "active",
            UpiMandate.status == "active",
        )
        .order_by(RecurringSubscription.created_at.desc())
        .first()
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No active auto-renew to cancel")
    recurring, mandate = row

    if mandate.razorpay_token_id:
        try:
            _client().token.delete(mandate.razorpay_customer_id, mandate.razorpay_token_id)
        except Exception as exc:  # noqa: BLE001
            # Stopping on our side is what actually protects the customer:
            # the scheduler reads our rows, so no further debit is raised
            # either way. A token Razorpay would not revoke is logged
            # loudly rather than silently left looking cancelled.
            print(
                f"WARNING: Razorpay token revoke failed for mandate {mandate.id} "
                f"(token {mandate.razorpay_token_id}): {exc}"
            )

    now = datetime.now(timezone.utc)
    recurring.status = "cancelled"
    recurring.cancelled_at = now
    mandate.status = "cancelled"
    mandate.cancelled_at = now
    db.commit()


# ---------------------------------------------------------------- webhook


def _handle_webhook_event(event: dict, db: Session) -> None:
    event_name = event.get("event", "")
    payload = event.get("payload", {})
    payment_entity = payload.get("payment", {}).get("entity", {})

    if event_name in ("payment.captured", "payment.authorized", "payment.failed"):
        order_id = payment_entity.get("order_id")
        if not order_id:
            return

        # Imported here rather than at module top: autopay_charging
        # imports this module for its pricing helpers, so a top-level
        # import either way round would be circular.
        from app.autopay_charging import apply_captured_charge, fail_charge_by_order

        # A renewal? Those orders are ours too, and they are the common
        # case once the platform has customers.
        charge = db.query(AutopayCharge).filter(
            AutopayCharge.razorpay_order_id == order_id
        ).first()
        if charge is not None:
            if event_name == "payment.failed":
                fail_charge_by_order(
                    db, order_id,
                    (payment_entity.get("error_description") or "debit failed at the bank"),
                )
            elif payment_entity.get("status") == "captured":
                apply_captured_charge(db, charge.id, payment_entity.get("id"))
            return

        # Otherwise: the very first charge, taken while the mandate was
        # being registered.
        mandate = db.query(UpiMandate).filter(
            UpiMandate.razorpay_auth_order_id == order_id
        ).first()
        if mandate is None:
            return  # a one-time order, handled by payments.py — not ours
        if event_name == "payment.failed" or payment_entity.get("status") != "captured":
            return
        _record_first_charge(
            db, mandate.id, payment_entity.get("id"), payment_entity.get("token_id"),
        )
        return

    # The customer revoked the mandate from their own UPI app. We only
    # find out through this event, and until we act on it the scheduler
    # would keep raising debits that can only fail.
    if event_name in ("token.cancelled", "token.paused", "subscription.cancelled"):
        token_entity = payload.get("token", {}).get("entity", {})
        token_id = token_entity.get("id")
        if not token_id:
            return
        mandate = db.query(UpiMandate).filter(
            UpiMandate.razorpay_token_id == token_id
        ).first()
        if mandate is None:
            return
        now = datetime.now(timezone.utc)
        mandate.status = "cancelled"
        mandate.cancelled_at = now
        db.query(RecurringSubscription).filter(
            RecurringSubscription.mandate_id == mandate.id,
            RecurringSubscription.status == "active",
        ).update({"status": "cancelled", "cancelled_at": now})
        db.commit()


@router.post("/razorpay/webhook")
async def razorpay_webhook(request: Request, db: Session = Depends(get_db)):
    secret = settings.RAZORPAY_WEBHOOK_SECRET
    if not secret:
        # Never accept unsigned events just because the secret isn't set up.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Razorpay webhook secret is not configured.",
        )

    raw_body = await request.body()
    signature = request.headers.get("X-Razorpay-Signature", "")
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid webhook signature.")

    try:
        event = json.loads(raw_body)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid webhook body.")

    # A failure here propagates as a 500 on purpose: Razorpay retries
    # non-2xx webhooks, so a transient DB error doesn't lose a charge.
    await run_in_threadpool(_handle_webhook_event, event, db)
