from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.duration_pricing import get_duration_months_and_discount
from app.deps import get_current_admin, get_current_superadmin
from app.models import (
    AdminUser, AutopayConfig, PlanPriceChange, RecurringSubscription, SubscriptionPlan,
    SubscriptionDuration, TaxConfig, UpiMandate,
)
from app.schemas import (
    SubscriptionPlanOut, SubscriptionPlanCreate, SubscriptionPlanUpdate,
    SubscriptionDurationOut, SubscriptionDurationCreate, SubscriptionDurationUpdate,
    TaxConfigOut, TaxConfigUpdate,
    AutopayConfigOut, AutopayConfigUpdate, PlanPriceImpactOut,
)

router = APIRouter(prefix="/admin/subscription-plans", tags=["admin-subscription-plans"])


# --------------------------------------------------------------------- Plans

@router.get("", response_model=list[SubscriptionPlanOut])
def list_plans_admin(
    current_admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Admin view — INCLUDES inactive plans (unlike the public GET
    /subscription-plans, which only ever returns active ones), so an
    admin can see and re-enable something they deactivated.
    """
    return db.query(SubscriptionPlan).order_by(SubscriptionPlan.display_order).all()


@router.post("", response_model=SubscriptionPlanOut, status_code=status.HTTP_201_CREATED)
def create_plan(
    payload: SubscriptionPlanCreate,
    current_admin: AdminUser = Depends(get_current_superadmin),
    db: Session = Depends(get_db),
):
    existing = db.query(SubscriptionPlan).filter(SubscriptionPlan.name == payload.name).first()
    if existing:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A plan with this name already exists.")
    plan = SubscriptionPlan(**payload.model_dump())
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


# ---------------------------------------------------------------- Durations

@router.get("/durations", response_model=list[SubscriptionDurationOut])
def list_durations_admin(
    current_admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return db.query(SubscriptionDuration).order_by(SubscriptionDuration.display_order).all()


@router.post("/durations", response_model=SubscriptionDurationOut, status_code=status.HTTP_201_CREATED)
def create_duration(
    payload: SubscriptionDurationCreate,
    current_admin: AdminUser = Depends(get_current_superadmin),
    db: Session = Depends(get_db),
):
    existing = db.query(SubscriptionDuration).filter(SubscriptionDuration.label == payload.label).first()
    if existing:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A duration with this label already exists.")
    duration = SubscriptionDuration(**payload.model_dump())
    db.add(duration)
    db.commit()
    db.refresh(duration)
    return duration


@router.put("/durations/{duration_id}", response_model=SubscriptionDurationOut)
def update_duration(
    duration_id: str,
    payload: SubscriptionDurationUpdate,
    current_admin: AdminUser = Depends(get_current_superadmin),
    db: Session = Depends(get_db),
):
    """Renaming a duration's label is safe going forward the same way a
    plan rename is (see update_plan) — existing Subscription/Payment
    rows keep whatever label string they were bought under; the
    get_duration_months_and_discount() lookup used at checkout falls
    back to a safe 1-month/0%-discount default if a stale label is
    ever looked up again, it never raises.
    """
    duration = db.query(SubscriptionDuration).filter(SubscriptionDuration.id == duration_id).first()
    if not duration:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Duration not found")

    data = payload.model_dump(exclude_unset=True)
    if "label" in data and data["label"] != duration.label:
        duplicate = db.query(SubscriptionDuration).filter(SubscriptionDuration.label == data["label"], SubscriptionDuration.id != duration.id).first()
        if duplicate:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A duration with this label already exists.")
    for field, value in data.items():
        setattr(duration, field, value)

    db.commit()
    db.refresh(duration)
    return duration


@router.patch("/durations/{duration_id}/toggle", response_model=SubscriptionDurationOut)
def toggle_duration(
    duration_id: str,
    current_admin: AdminUser = Depends(get_current_superadmin),
    db: Session = Depends(get_db),
):
    duration = db.query(SubscriptionDuration).filter(SubscriptionDuration.id == duration_id).first()
    if not duration:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Duration not found")
    duration.is_active = not duration.is_active
    db.commit()
    db.refresh(duration)
    return duration


# --------------------------------------------------------------------- Tax

@router.get("/tax", response_model=TaxConfigOut)
def get_tax_config_admin(
    current_admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    config = db.query(TaxConfig).first()
    if not config:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Tax config is not set up. Run the seed script or insert a row into tax_config.",
        )
    return config


@router.put("/tax", response_model=TaxConfigOut)
def update_tax_config(
    payload: TaxConfigUpdate,
    current_admin: AdminUser = Depends(get_current_superadmin),
    db: Session = Depends(get_db),
):
    """Single-row table — updates the one existing row, or creates it
    if it somehow doesn't exist yet (normally seeded once via
    seed_data.py). Every checkout (Razorpay and Stripe) reads this
    live, so a change here applies to the very next checkout with no
    redeploy needed.
    """
    config = db.query(TaxConfig).first()
    if not config:
        config = TaxConfig(gst_percent=payload.gst_percent)
        db.add(config)
    else:
        config.gst_percent = payload.gst_percent
    db.commit()
    db.refresh(config)
    return config


# ----------------------------------------------------------- Auto-renew

@router.get("/autopay-config", response_model=AutopayConfigOut)
def get_autopay_config_admin(
    current_admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    config = db.query(AutopayConfig).first()
    if not config:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Auto-renew config is not set up. Run the seed script or insert a row into autopay_config.",
        )
    return config


@router.put("/autopay-config", response_model=AutopayConfigOut)
def update_autopay_config(
    payload: AutopayConfigUpdate,
    current_admin: AdminUser = Depends(get_current_superadmin),
    db: Session = Depends(get_db),
):
    """Single-row table, same shape as /tax above — the charging jobs
    read it live, so a change applies to the next renewal with no
    redeploy.

    One of these settings is not like the others. mandate_multiple
    decides the ceiling a customer approves in their UPI app, and that
    ceiling is fixed for the life of their mandate. Changing it here
    reaches NOBODY who has already subscribed; it only applies to people
    who sign up afterwards. The bounds live on AutopayConfigUpdate, and
    notify_hours_before's floor of 25 is the bank's rule rather than
    ours — below it no debit is permitted at all.
    """
    config = db.query(AutopayConfig).first()
    if not config:
        config = AutopayConfig()
        db.add(config)
    for field, value in payload.model_dump().items():
        setattr(config, field, value)
    db.commit()
    db.refresh(config)
    return config


@router.get("/{plan_id}/price-impact", response_model=PlanPriceImpactOut)
def plan_price_impact(
    plan_id: str,
    new_base_price: Decimal,
    new_per_extra_screen: Decimal = Decimal("0"),
    current_admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Who a price change would reach, asked BEFORE it is saved.

    The admin screen calls this when the price field is edited and shows
    the answer in the confirmation step. A typed figure becomes real
    money taken from real people at their next renewal, and the cheapest
    moment to catch a wrong one is before Save.

    `over_ceiling_count` is the group that matters most: subscribers
    whose approved mandate ceiling is below the new price. Their debits
    would simply be refused by the bank, and they have to approve a
    fresh mandate before they can be charged at all.
    """
    plan = db.query(SubscriptionPlan).filter(SubscriptionPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")

    rows = (
        db.query(RecurringSubscription, UpiMandate)
        .join(UpiMandate, UpiMandate.id == RecurringSubscription.mandate_id)
        .filter(RecurringSubscription.plan_id == plan.id,
                RecurringSubscription.status == "active")
        .all()
    )

    tax_row = db.query(TaxConfig).first()
    gst = Decimal(tax_row.gst_percent) if tax_row else Decimal("18")

    over_ceiling = 0
    for recurring, mandate in rows:
        months, discount = get_duration_months_and_discount(recurring.duration_label, db)
        monthly = Decimal(new_base_price) + (recurring.screens - 1) * Decimal(new_per_extra_screen)
        base = (monthly * months * (Decimal("1") - Decimal(str(discount)))).quantize(Decimal("1"))
        total = (base + base * gst / Decimal("100")).quantize(Decimal("1"))
        if total > Decimal(mandate.max_amount):
            over_ceiling += 1

    return PlanPriceImpactOut(
        plan_name=plan.name,
        current_base_price=Decimal(plan.base_price),
        new_base_price=Decimal(new_base_price),
        affected_subscriber_count=len(rows),
        over_ceiling_count=over_ceiling,
    )


# ------------------------------------------------------- Plans (catch-all)
# Declared LAST — "/{plan_id}" is a single-segment catch-all that must
# not risk shadowing any literal path above it (see route-ordering note
# at the top of this file).

@router.put("/{plan_id}", response_model=SubscriptionPlanOut)
def update_plan(
    plan_id: str,
    payload: SubscriptionPlanUpdate,
    current_admin: AdminUser = Depends(get_current_superadmin),
    db: Session = Depends(get_db),
):
    """Renaming a plan is safe for FUTURE purchases (the name is what
    gets snapshotted onto new Subscription rows going forward) — access
    for EXISTING subscribers who bought under the old name still works,
    since routers/videos.py's _subscription_grants_section falls back
    to the old Play/Archive/Both convention only if the name can no
    longer be found here at all (e.g. the plan is later deleted, which
    this endpoint doesn't offer — only deactivate).
    """
    plan = db.query(SubscriptionPlan).filter(SubscriptionPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")

    data = payload.model_dump(exclude_unset=True)
    if "name" in data and data["name"] != plan.name:
        duplicate = db.query(SubscriptionPlan).filter(SubscriptionPlan.name == data["name"], SubscriptionPlan.id != plan.id).first()
        if duplicate:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A plan with this name already exists.")

    old_base = Decimal(plan.base_price)
    old_screen = Decimal(plan.per_extra_screen)

    for field, value in data.items():
        setattr(plan, field, value)

    # A price change reaches people who are already subscribed: their
    # next auto-renew is priced from the plan, live, so the new figure
    # applies from their next charge. That is the behaviour the client
    # asked for, and it is exactly why it cannot be silent — the first
    # those customers would otherwise hear of it is their bank warning
    # them 24 hours before more money leaves than last month.
    #
    # The row written here is the instruction to tell them. The sending
    # itself is a scheduler job, because a plan with ten thousand
    # subscribers must not hold an admin's Save button open while SMTP
    # works through them one at a time.
    price_changed = (
        Decimal(plan.base_price) != old_base
        or Decimal(plan.per_extra_screen) != old_screen
    )
    if price_changed:
        affected = (
            db.query(RecurringSubscription)
            .filter(RecurringSubscription.plan_id == plan.id,
                    RecurringSubscription.status == "active")
            .count()
        )
        db.add(PlanPriceChange(
            plan_id=plan.id,
            plan_name=plan.name,
            admin_id=current_admin.id,
            old_base_price=old_base,
            new_base_price=Decimal(plan.base_price),
            old_per_extra_screen=old_screen,
            new_per_extra_screen=Decimal(plan.per_extra_screen),
            affected_subscriber_count=affected,
        ))

    db.commit()
    db.refresh(plan)
    return plan


@router.patch("/{plan_id}/toggle", response_model=SubscriptionPlanOut)
def toggle_plan(
    plan_id: str,
    current_admin: AdminUser = Depends(get_current_superadmin),
    db: Session = Depends(get_db),
):
    """Activate/deactivate — deliberately no delete endpoint. Existing
    Subscription rows reference a plan by name (see update_plan's
    docstring), so removing the catalog row entirely would be a real
    foreign-key/history risk for anyone still subscribed; deactivating
    just hides it from new purchases (GET /subscription-plans already
    filters to is_active=True) without touching access for current
    subscribers.
    """
    plan = db.query(SubscriptionPlan).filter(SubscriptionPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")
    plan.is_active = not plan.is_active
    db.commit()
    db.refresh(plan)
    return plan
