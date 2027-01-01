"""Retiring an auto-renew the customer has replaced.

A customer who already has auto-renew on and then buys a different plan
used to be refused ("cancel it first"). Instead the purchase goes ahead
and the old one is retired for them — but only AFTER the new plan's
first payment has succeeded, so abandoning checkout half way never costs
anyone the auto-renew they already had.

Rewritten in January 2027 for the variable-mandate flow. Two things
changed, and the second is the reason this file was worth rewriting
rather than deleting:

  * it reads recurring_subscriptions, not the retired
    autopay_subscriptions table;
  * it now REVOKES the old mandate at Razorpay. Cancelling only on our
    side stops the debits, but the mandate itself stays live in the
    customer's UPI app — so someone who switched plans twice would see
    three AutoPay entries for theomy sitting in PhonePe and have no way
    to tell which one is real. Nothing would charge them twice; it
    simply looks alarming, which is its own kind of harm.

Pay-per-video and pay-per-stream are one-time orders and never come
through here: buying one leaves the subscription and its mandate alone.
"""
import uuid
from datetime import datetime, timezone
from typing import Optional

import razorpay
from sqlalchemy.orm import Session

from app.config import settings
from app.models import RecurringSubscription, UpiMandate


def cancel_other_autopays(db: Session, user_id: uuid.UUID,
                          keep_mandate_id: Optional[uuid.UUID] = None) -> None:
    """Cancel every ACTIVE auto-renew of this user except the one on
    `keep_mandate_id`, and revoke each retired mandate at Razorpay.

    Never raises. Every caller is a payment that has ALREADY succeeded,
    and a customer who has just paid should not see an error because a
    mandate somewhere else could not be tidied up. A mandate Razorpay
    refuses to revoke is logged loudly and still marked cancelled on our
    side, so no further debit is raised against it either way — the
    scheduler reads our rows, not Razorpay's.
    """
    rows = (
        db.query(RecurringSubscription)
        .filter(RecurringSubscription.user_id == user_id,
                # "halted" counts too. A subscription the scheduler
                # stopped is still a live row pointing at a live mandate
                # at Razorpay; left behind, it would keep showing the
                # paused card next to the plan the customer has just
                # bought, and leave its mandate registered at the bank.
                RecurringSubscription.status.in_(("active", "halted")))
        .all()
    )
    if keep_mandate_id is not None:
        rows = [r for r in rows if r.mandate_id != keep_mandate_id]
    if not rows:
        return

    now = datetime.now(timezone.utc)
    mandate_ids = {r.mandate_id for r in rows}
    for row in rows:
        row.status = "cancelled"
        row.cancelled_at = now

    client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
    for mandate in db.query(UpiMandate).filter(UpiMandate.id.in_(mandate_ids)).all():
        if mandate.status != "active":
            continue
        if mandate.razorpay_token_id and mandate.razorpay_customer_id:
            try:
                client.token.delete(mandate.razorpay_customer_id, mandate.razorpay_token_id)
            except Exception as exc:  # noqa: BLE001
                print(
                    f"WARNING: couldn't revoke mandate {mandate.id} at Razorpay "
                    f"(token {mandate.razorpay_token_id}) — it will stay visible in the "
                    f"customer's UPI app even though nothing will charge it: {exc}"
                )
        mandate.status = "cancelled"
        mandate.cancelled_at = now

    db.commit()
