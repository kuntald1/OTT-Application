"""Raising the monthly (or half-yearly, or yearly) UPI Autopay debits.

Registration and the first charge live in routers/autopay.py. This is
everything that happens afterwards, without the customer present.

A debit is not one call. NPCI requires the customer to be told the exact
amount at least 24 hours before money moves, so Razorpay splits it in two:

  1. NOTIFY  — create an order carrying a `notification` object with the
     token id. Razorpay sends the pre-debit notice off that. The debit is
     not allowed until `payment_after`, which we set to the cycle's due
     date.
  2. DEBIT   — call payments/create/recurring against that same order,
     on or after the due date.

Those two passes are separate scheduler jobs, and autopay_charges is the
record that joins them: one row per cycle, walking
scheduled -> notified -> submitted -> captured (or failed). The unique
constraint on (recurring_subscription_id, scheduled_for) is what makes
the whole thing safe to poll — two runs that both decide a cycle is due
cannot both debit, because the second insert fails.

Nothing here extends anybody's access. That happens only when money has
actually arrived, in apply_captured_charge(), called from the
payment.captured webhook.
"""
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.exc import IntegrityError

from app.database import SessionLocal
from app.duration_pricing import get_duration_months_and_discount
from app.models import (
    AutopayCharge, AutopayConfig, Payment, PaymentGateway, PaymentStatus,
    PlanPriceChange, PriceChangeNotice, RecurringSubscription, RewardConfig,
    Subscription, SubscriptionPlan, TaxConfig, UpiMandate, User,
)
from app.notifications import (
    send_autopay_charge_email, send_autopay_charge_whatsapp,
    send_autopay_reminder_email, send_autopay_reminder_whatsapp,
    send_price_change_email,
)
from app.rewards import award_referral_if_due, points_for_amount, record_points
from app.routers.autopay import (
    _add_months, _client, _points_to_spend, _price_cycle,
)
from app.subscription_expiry import end_of_day_ist

logger = logging.getLogger(__name__)

# Razorpay will not let the debit happen until 25 hours after the
# pre-debit notice is delivered, so a cycle has to be notified further
# ahead than that. The exact lead time is autopay_config.
# notify_hours_before; this is only the floor we refuse to go below.
MIN_NOTICE_HOURS = 25


def _amounts_for_cycle(db, recurring: RecurringSubscription, user: User,
                       config: AutopayConfig):
    """What this cycle costs, priced fresh at the moment the customer is
    told about it.

    Fresh rather than copied from last time, because that is the whole
    point of the rewrite: an admin may have changed the plan price, and
    the customer may have earned or spent reward points since. Once this
    figure is written onto the charge row it does NOT move again — it has
    been sent to the customer's bank, and the amount debited has to be
    the amount they were told.

    Returns (base, points_used, tax, total) or None if the plan is gone.
    """
    plan = db.query(SubscriptionPlan).filter(
        SubscriptionPlan.id == recurring.plan_id
    ).first()
    if plan is None or not plan.is_active:
        return None
    tax_row = db.query(TaxConfig).first()
    gst_percent = tax_row.gst_percent if tax_row else Decimal("18")

    full_base, _, _, _ = _price_cycle(
        db, plan, recurring.duration_label, recurring.screens, gst_percent,
        points_requested=0, points_available=0,
    )
    points_requested = (
        _points_to_spend(db, config, user, full_base)
        if recurring.use_reward_points else 0
    )
    base, points_used, tax, total = _price_cycle(
        db, plan, recurring.duration_label, recurring.screens, gst_percent,
        points_requested=points_requested,
        points_available=int(user.reward_points_balance or 0),
    )
    if total < Decimal(config.min_charge_amount):
        total = Decimal(config.min_charge_amount)
    return base, points_used, tax, total


def _attempt_number(db, recurring: RecurringSubscription) -> int:
    """Which try this is for the current cycle.

    Counted from the failed charges that have piled up since the last one
    that actually went through, so a customer whose card bounced twice in
    March starts from 1 again in April.
    """
    last_ok = (
        db.query(AutopayCharge)
        .filter(AutopayCharge.recurring_subscription_id == recurring.id,
                AutopayCharge.status == "captured")
        .order_by(AutopayCharge.scheduled_for.desc())
        .first()
    )
    query = db.query(AutopayCharge).filter(
        AutopayCharge.recurring_subscription_id == recurring.id,
        AutopayCharge.status == "failed",
    )
    if last_ok is not None:
        query = query.filter(AutopayCharge.scheduled_for > last_ok.scheduled_for)
    return query.count() + 1


# ------------------------------------------------------------ pass 1: notify


def notify_due_autopay_charges():
    """Tell the customer, and open the order the debit will run against.

    Runs well ahead of the due date — autopay_config.notify_hours_before,
    26 by default, because Razorpay will not permit the debit until 25
    hours after the notice lands.
    """
    try:
        db = SessionLocal()
    except Exception:
        logger.exception("notify_due_autopay_charges: couldn't open a database session")
        return

    try:
        config = db.query(AutopayConfig).first()
        if config is None:
            logger.error("notify_due_autopay_charges: autopay_config row is missing — "
                         "no renewals will be charged until it exists")
            return

        lead_hours = max(int(config.notify_hours_before or 0), MIN_NOTICE_HOURS)
        now = datetime.now(timezone.utc)
        window_end = now + timedelta(hours=lead_hours)

        due = (
            db.query(RecurringSubscription, UpiMandate)
            .join(UpiMandate, UpiMandate.id == RecurringSubscription.mandate_id)
            .filter(
                RecurringSubscription.status == "active",
                RecurringSubscription.next_charge_at.isnot(None),
                RecurringSubscription.next_charge_at <= window_end,
                UpiMandate.status == "active",
                UpiMandate.razorpay_token_id.isnot(None),
            )
            .all()
        )

        for recurring, mandate in due:
            scheduled_for = recurring.next_charge_at
            if scheduled_for.tzinfo is None:  # defensive: treat naive as UTC
                scheduled_for = scheduled_for.replace(tzinfo=timezone.utc)

            already = (
                db.query(AutopayCharge)
                .filter(AutopayCharge.recurring_subscription_id == recurring.id,
                        AutopayCharge.scheduled_for == scheduled_for)
                .first()
            )
            if already:
                continue

            user = db.query(User).filter(User.id == recurring.user_id).first()
            if user is None:
                continue

            amounts = _amounts_for_cycle(db, recurring, user, config)
            if amounts is None:
                logger.error(
                    "Auto-renew %s points at a plan that is gone or inactive — skipping the "
                    "charge due %s rather than guessing a price", recurring.id, scheduled_for,
                )
                continue
            base, points_used, tax, total = amounts

            # The ceiling the customer approved is a hard wall: the bank
            # rejects anything above it. Better to stop here, with a row
            # that says why, than to send a notice for a debit that
            # cannot succeed.
            if Decimal(total) > Decimal(mandate.max_amount):
                logger.error(
                    "Auto-renew %s needs Rs %s but the mandate ceiling is Rs %s — the customer "
                    "has to approve a new mandate. Halting this subscription.",
                    recurring.id, total, mandate.max_amount,
                )
                recurring.status = "halted"
                db.commit()
                continue

            # Claim the cycle BEFORE talking to Razorpay. If two workers
            # race, the unique constraint stops the second one here, long
            # before any money is involved.
            charge = AutopayCharge(
                recurring_subscription_id=recurring.id,
                user_id=user.id,
                scheduled_for=scheduled_for,
                base_amount=base,
                reward_points_used=points_used,
                tax_amount=tax,
                total_amount=total,
                status="scheduled",
                attempt_no=_attempt_number(db, recurring),
            )
            db.add(charge)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()  # another worker got this cycle first
                continue
            db.refresh(charge)

            try:
                order = _client().order.create({
                    "amount": int(Decimal(total) * 100),
                    "currency": "INR",
                    "payment_capture": True,
                    "receipt": str(charge.id),
                    "notification": {
                        "token_id": mandate.razorpay_token_id,
                        # The exact moment the debit becomes allowed. Set
                        # to the cycle's own due date so the customer is
                        # never charged early, whatever time the notice
                        # actually lands.
                        "payment_after": int(scheduled_for.timestamp()),
                    },
                    "notes": {
                        "user_id": str(user.id),
                        "recurring_subscription_id": str(recurring.id),
                        "plan_name": recurring.plan_name,
                    },
                })
            except Exception as exc:  # noqa: BLE001
                charge.status = "failed"
                charge.last_error = f"order create failed: {exc}"[:2000]
                db.commit()
                logger.exception("Pre-debit order failed for auto-renew %s", recurring.id)
                continue

            charge.razorpay_order_id = order["id"]
            charge.status = "notified"
            charge.notified_at = datetime.now(timezone.utc)
            db.commit()

            # Our own warning, on top of the bank's. It names the plan
            # and says how to stop, which an amount alone does not.
            try:
                if user.phone:
                    send_autopay_reminder_whatsapp(
                        user.phone, recurring.plan_name, total, scheduled_for,
                    )
                send_autopay_reminder_email(
                    user.email, recurring.plan_name, total,
                    recurring.duration_label, scheduled_for,
                )
            except Exception:
                logger.exception("Auto-renew reminder failed for user %s", user.id)

            logger.info(
                "Notified auto-renew %s: Rs %s due %s (order %s)",
                recurring.id, total, scheduled_for, order["id"],
            )
    except Exception:
        logger.exception("notify_due_autopay_charges failed")
    finally:
        db.close()


# ------------------------------------------------------------- pass 2: debit


def debit_notified_autopay_charges():
    """Actually take the money, for cycles whose notice has matured.

    Two conditions, both required: the due date has arrived, and at least
    MIN_NOTICE_HOURS have passed since the notice went out. The second is
    Razorpay's rule, not ours, and a debit raised early is simply refused.
    """
    try:
        db = SessionLocal()
    except Exception:
        logger.exception("debit_notified_autopay_charges: couldn't open a database session")
        return

    try:
        now = datetime.now(timezone.utc)
        ready = (
            db.query(AutopayCharge)
            .filter(
                AutopayCharge.status == "notified",
                AutopayCharge.scheduled_for <= now,
                AutopayCharge.notified_at <= now - timedelta(hours=MIN_NOTICE_HOURS),
            )
            .all()
        )

        for charge in ready:
            recurring = db.query(RecurringSubscription).filter(
                RecurringSubscription.id == charge.recurring_subscription_id
            ).first()
            if recurring is None or recurring.status != "active":
                charge.status = "skipped"
                charge.last_error = "subscription was cancelled before the due date"
                db.commit()
                continue

            mandate = db.query(UpiMandate).filter(
                UpiMandate.id == recurring.mandate_id
            ).first()
            if mandate is None or mandate.status != "active" or not mandate.razorpay_token_id:
                charge.status = "skipped"
                charge.last_error = "mandate is no longer active"
                db.commit()
                continue

            user = db.query(User).filter(User.id == charge.user_id).first()
            if user is None:
                charge.status = "skipped"
                charge.last_error = "user no longer exists"
                db.commit()
                continue

            # Mark it submitted BEFORE the call. If the process dies
            # mid-request the row does not look chargeable again, which
            # is the right way round: a missed debit can be retried by
            # hand, a double debit cannot be undone as easily.
            charge.status = "submitted"
            db.commit()

            try:
                payment = _client().payment.createRecurring({
                    "email": user.email,
                    "contact": user.phone or "",
                    "amount": int(Decimal(charge.total_amount) * 100),
                    "currency": "INR",
                    "order_id": charge.razorpay_order_id,
                    "customer_id": mandate.razorpay_customer_id,
                    "token": mandate.razorpay_token_id,
                    "recurring": True,
                    "description": f"{recurring.plan_name} — {recurring.duration_label}",
                })
            except Exception as exc:  # noqa: BLE001
                _mark_charge_failed(db, charge, recurring, f"debit failed: {exc}")
                logger.exception("Auto-renew debit failed for charge %s", charge.id)
                continue

            charge.razorpay_payment_id = payment.get("razorpay_payment_id") or payment.get("id")
            db.commit()

            # Usually the money lands asynchronously and the
            # payment.captured webhook finishes the job. When Razorpay
            # reports it captured straight away (test mode does), there
            # is no reason to wait for the webhook.
            if payment.get("status") == "captured" and charge.razorpay_payment_id:
                apply_captured_charge(db, charge.id, charge.razorpay_payment_id)

            logger.info("Submitted auto-renew debit for charge %s (payment %s)",
                        charge.id, charge.razorpay_payment_id)
    except Exception:
        logger.exception("debit_notified_autopay_charges failed")
    finally:
        db.close()


def _mark_charge_failed(db, charge: AutopayCharge, recurring: RecurringSubscription,
                        reason: str) -> None:
    """Record a failed attempt and decide whether to try again.

    Retries are a day apart and capped by autopay_config.
    max_charge_attempts. Past that the subscription is halted rather than
    retried forever — at that point something needs the customer's
    attention (no balance, a revoked mandate), and hammering their bank
    helps nobody.

    Access is deliberately NOT cut here. subscriptions.expires_at already
    carries the grace days, so someone whose payment bounces keeps
    watching while the retries run and simply lapses if they never
    succeed.
    """
    config = db.query(AutopayConfig).first()
    max_attempts = int(config.max_charge_attempts) if config else 3

    charge.status = "failed"
    charge.last_error = reason[:2000]
    db.commit()

    if charge.attempt_no >= max_attempts:
        recurring.status = "halted"
        db.commit()
        logger.error(
            "Auto-renew %s halted after %s failed attempts", recurring.id, charge.attempt_no,
        )
        return

    # Move the cycle a day out. The notify pass will pick it up again,
    # write a fresh charge row with the next attempt number, and send a
    # new pre-debit notice — a new debit needs a new notice, it cannot
    # reuse the old one.
    recurring.next_charge_at = charge.scheduled_for + timedelta(days=1)
    db.commit()


# ----------------------------------------------------------- money arrived


def apply_captured_charge(db, charge_id, razorpay_payment_id: str):
    """Money is in: extend access, write the invoice row, move the points.

    Called from the payment.captured webhook, and directly by the debit
    pass when Razorpay captures synchronously. Idempotent on the Razorpay
    payment id, so both arriving is harmless.
    """
    charge = (
        db.query(AutopayCharge)
        .filter(AutopayCharge.id == charge_id)
        .with_for_update()
        .first()
    )
    if charge is None:
        return None
    if charge.status == "captured":
        db.rollback()
        return None

    existing = db.query(Payment).filter(
        Payment.gateway_payment_id == razorpay_payment_id
    ).first()
    if existing:
        db.rollback()
        return existing

    recurring = db.query(RecurringSubscription).filter(
        RecurringSubscription.id == charge.recurring_subscription_id
    ).first()
    user = db.query(User).filter(User.id == charge.user_id).first()
    if recurring is None or user is None:
        db.rollback()
        return None

    config = db.query(AutopayConfig).first()
    grace_days = int(config.grace_days) if config else 3
    grace = timedelta(days=grace_days)
    months, _ = get_duration_months_and_discount(recurring.duration_label, db)
    now = datetime.now(timezone.utc)

    subscription = None
    if recurring.subscription_id:
        subscription = db.query(Subscription).filter(
            Subscription.id == recurring.subscription_id
        ).first()

    if subscription is None:
        # Shouldn't happen — the first charge creates it — but a renewal
        # is no place to lose somebody's access over a missing row.
        subscription = Subscription(
            user_id=user.id,
            plan_name=recurring.plan_name,
            duration_label=recurring.duration_label,
            screens=recurring.screens,
            price=charge.total_amount,
            is_active=True,
            expires_at=end_of_day_ist(_add_months(now, months)) + grace,
        )
        db.add(subscription)
        db.flush()
        recurring.subscription_id = subscription.id
        period_end = _add_months(now, months)
    else:
        # expires_at carries the grace days, so the paid period really
        # ended `grace` earlier. Bill on from there when the customer is
        # still inside their period, so the cycles stay continuous; start
        # from now if access had already lapsed, so a long-halted mandate
        # that recovers does not hand out backdated time.
        current_expiry = subscription.expires_at
        if current_expiry.tzinfo is None:  # defensive: treat naive as UTC
            current_expiry = current_expiry.replace(tzinfo=timezone.utc)
        still_running = now <= current_expiry
        period_start = current_expiry - grace if still_running else now
        anchor_day = (
            subscription.started_at.day
            if (still_running and subscription.started_at) else None
        )
        period_end = _add_months(period_start, months, anchor_day)
        subscription.expires_at = end_of_day_ist(period_end) + grace
        subscription.is_active = True
        subscription.plan_name = recurring.plan_name
        subscription.duration_label = recurring.duration_label
        subscription.screens = recurring.screens
        subscription.price = charge.total_amount

    payment = Payment(
        user_id=user.id,
        subscription_id=subscription.id,
        gateway=PaymentGateway.razorpay,
        gateway_order_id=charge.razorpay_order_id,
        gateway_payment_id=razorpay_payment_id,
        plan_name=recurring.plan_name,
        duration_label=recurring.duration_label,
        screens=recurring.screens,
        base_amount=charge.base_amount,
        tax_amount=charge.tax_amount,
        total_amount=charge.total_amount,
        reward_points_used=charge.reward_points_used,
        currency="INR",
        status=PaymentStatus.paid,
    )
    db.add(payment)
    db.flush()

    charge.status = "captured"
    charge.razorpay_payment_id = razorpay_payment_id
    charge.payment_id = payment.id
    charge.charged_at = now
    recurring.next_charge_at = period_end

    # Points spent, then points earned — the same two ledger sources and
    # the same single balance update as every other payment path.
    reward_config = db.query(RewardConfig).first()
    if reward_config:
        points_earned = points_for_amount(reward_config, payment.total_amount, "autopay")
    else:
        points_earned = 0
        logger.error(
            "reward_config is empty — autopay charge %s earned 0 reward points",
            razorpay_payment_id,
        )

    if charge.reward_points_used:
        record_points(db, user.id, -charge.reward_points_used, "redeemed",
                      reference_id=payment.id,
                      note=f"Redeemed against {payment.plan_name}")

    user.reward_points_balance = max(
        0, (user.reward_points_balance or 0) - int(charge.reward_points_used or 0)
    ) + points_earned

    record_points(db, user.id, points_earned, "autopay",
                  amount=payment.total_amount, reference_id=payment.id,
                  note=payment.plan_name)

    award_referral_if_due(db, user, payment_id=payment.id)

    db.commit()
    db.refresh(payment)

    try:
        if user.phone:
            send_autopay_charge_whatsapp(
                user.phone, payment.plan_name, payment.total_amount,
                payment.duration_label, recurring.next_charge_at, False,
            )
        send_autopay_charge_email(
            user.email, payment.plan_name, payment.total_amount,
            payment.tax_amount, payment.duration_label, payment.screens,
            recurring.next_charge_at, False,
        )
    except Exception:
        logger.exception("Auto-renew charge notification failed for payment %s", payment.id)

    logger.info("Captured auto-renew charge %s — next charge %s",
                charge.id, recurring.next_charge_at)
    return payment


def fail_charge_by_order(db, razorpay_order_id: str, reason: str) -> None:
    """The payment.failed webhook's way in.

    Matched on the ORDER rather than the payment: a debit can fail before
    we ever hear a payment id back, and the order is ours from the moment
    the notice went out.
    """
    charge = db.query(AutopayCharge).filter(
        AutopayCharge.razorpay_order_id == razorpay_order_id
    ).first()
    if charge is None or charge.status in ("captured", "failed", "skipped"):
        return
    recurring = db.query(RecurringSubscription).filter(
        RecurringSubscription.id == charge.recurring_subscription_id
    ).first()
    if recurring is None:
        return
    _mark_charge_failed(db, charge, recurring, reason)


# --------------------------------------------------- price change notices


def send_pending_price_change_notices():
    """Email everyone a price change reaches.

    Triggered by a row in plan_price_changes, which the admin screen
    writes when a price is saved. Sending happens here rather than in
    that request because a plan with thousands of subscribers would
    otherwise hold the Save button open while SMTP works through them.

    price_change_notices is the guard: one row per person per change,
    with a unique constraint behind it, so a run that dies half way
    resumes instead of emailing the first half twice.

    The message differs for the minority whose approved ceiling is below
    the new price. Their renewal cannot go through at all, so they are
    asked to re-approve rather than simply told.
    """
    try:
        db = SessionLocal()
    except Exception:
        logger.exception("send_pending_price_change_notices: couldn't open a database session")
        return

    try:
        pending = (
            db.query(PlanPriceChange)
            .filter(PlanPriceChange.emails_started_at.is_(None))
            .order_by(PlanPriceChange.changed_at)
            .all()
        )
        if not pending:
            return

        tax_row = db.query(TaxConfig).first()
        gst = Decimal(tax_row.gst_percent) if tax_row else Decimal("18")

        for change in pending:
            change.emails_started_at = datetime.now(timezone.utc)
            db.commit()

            plan = db.query(SubscriptionPlan).filter(
                SubscriptionPlan.id == change.plan_id
            ).first()
            if plan is None:
                continue

            rows = (
                db.query(RecurringSubscription, UpiMandate, User)
                .join(UpiMandate, UpiMandate.id == RecurringSubscription.mandate_id)
                .join(User, User.id == RecurringSubscription.user_id)
                .filter(RecurringSubscription.plan_id == change.plan_id,
                        RecurringSubscription.status == "active")
                .all()
            )

            for recurring, mandate, user in rows:
                already = (
                    db.query(PriceChangeNotice)
                    .filter(PriceChangeNotice.price_change_id == change.id,
                            PriceChangeNotice.user_id == user.id)
                    .first()
                )
                if already:
                    continue

                months, discount = get_duration_months_and_discount(recurring.duration_label, db)

                def _cycle_total(base_price, per_screen):
                    monthly = Decimal(base_price) + (recurring.screens - 1) * Decimal(per_screen)
                    base = (monthly * months * (Decimal("1") - Decimal(str(discount)))).quantize(Decimal("1"))
                    return (base + base * gst / Decimal("100")).quantize(Decimal("1"))

                old_total = _cycle_total(change.old_base_price, change.old_per_extra_screen)
                new_total = _cycle_total(change.new_base_price, change.new_per_extra_screen)
                if old_total == new_total:
                    continue  # their screen count makes this change a no-op

                notice = PriceChangeNotice(price_change_id=change.id, user_id=user.id)
                db.add(notice)
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()  # another run got there first
                    continue

                try:
                    send_price_change_email(
                        user.email, recurring.plan_name, old_total, new_total,
                        recurring.duration_label, recurring.next_charge_at,
                        needs_new_mandate=new_total > Decimal(mandate.max_amount),
                    )
                except Exception:
                    logger.exception("Price change email failed for user %s", user.id)

            logger.info("Price change notices sent for %s (%s subscribers)",
                        change.plan_name, len(rows))
    except Exception:
        logger.exception("send_pending_price_change_notices failed")
    finally:
        db.close()
