"""Switching subscription plans while an auto-renew (UPI Autopay) is on.

A customer who has auto-renew on and buys a DIFFERENT subscription plan used to
be refused ("Cancel it first"). Now the purchase goes ahead and the old mandate
is cancelled for them - but only AFTER the new plan's first payment has
succeeded. Cancelling earlier would leave someone with no auto-renew at all if
they abandoned checkout half way.

Pay-per-video and pay-per-stream are one-time orders and never come through
here: buying one of those leaves the subscription and its auto-renew alone.
"""
import uuid
from datetime import datetime, timezone
from typing import Optional

import razorpay
from sqlalchemy.orm import Session

from app.config import settings
from app.models import AutopaySubscription


def cancel_other_autopays(db: Session, user_id: uuid.UUID, keep_autopay_id: Optional[uuid.UUID] = None) -> None:
    """Cancel every ACTIVE auto-renew of this user except `keep_autopay_id`.

    Same Razorpay call and same "already finished on their side counts as
    cancelled" rule as POST /payments/autopay/cancel. A mandate Razorpay will
    not cancel is left as it is - still "active", so it stays visible and the
    customer can turn it off from Manage Profile - and is logged loudly. It
    never raises: the caller's payment has already succeeded.
    """
    rows = db.query(AutopaySubscription).filter(
        AutopaySubscription.user_id == user_id,
        AutopaySubscription.status == "active",
    ).all()
    rows = [r for r in rows if keep_autopay_id is None or r.id != keep_autopay_id]
    if not rows:
        return

    client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
    now = datetime.now(timezone.utc)
    for row in rows:
        try:
            client.subscription.cancel(row.razorpay_subscription_id)
        except Exception as exc:
            try:
                remote_status = client.subscription.fetch(row.razorpay_subscription_id).get("status")
            except Exception:
                remote_status = None
            if remote_status not in ("cancelled", "completed", "expired"):
                print(
                    f"ERROR: could not cancel old auto-renew {row.razorpay_subscription_id} for user "
                    f"{user_id} after a plan switch - cancel it by hand in the Razorpay dashboard: {exc}"
                )
                continue
        row.status = "cancelled"
        row.cancelled_at = now
    db.commit()
