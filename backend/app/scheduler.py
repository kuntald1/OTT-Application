"""Background scheduler for time-based auto-actions — currently just
"publish this video once its scheduled time arrives" (Admin > Video
Review > Schedule). This is NOT a database trigger: Postgres triggers
fire on row events (INSERT/UPDATE/DELETE), not on the passage of time,
so there's no native "run this when a timestamp is reached" mechanism
in plain Postgres (that would need the pg_cron extension installed on
the DB server itself, which this deployment doesn't have set up).

Instead, this runs a lightweight polling job INSIDE the FastAPI
process itself, using APScheduler — every POLL_INTERVAL_SECONDS, it
asks the database "which scheduled videos are now due?" and publishes
them. Simple, needs no extra infrastructure (no Postgres extension, no
separate worker container, no Celery/Redis), and fits this app's
existing single-backend-container deployment. The tradeoff: a video
can publish up to POLL_INTERVAL_SECONDS late (never early), which is
fine for a "publish around this time" feature — not suitable for
something needing sub-second precision.
"""
import logging
from datetime import datetime, timezone

from apscheduler.schedulers.background import BackgroundScheduler

from app.database import SessionLocal
from app.models import Video, VideoStatus
from app.autopay_charging import (
    debit_notified_autopay_charges, notify_due_autopay_charges,
    send_pending_price_change_notices,
)
from app.routers.recommendations import compute_and_store_embedding

logger = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 60

# UPI Autopay charging (the variable-mandate flow in
# app/autopay_charging.py). Two passes, because a debit is two steps a
# day apart: the notice goes out first, the money moves afterwards.
#
# Notifying hourly is plenty — the lead time is a whole day, so an hour
# either way changes nothing. The debit pass runs four times an hour so
# that a charge goes out soon after its due moment rather than sitting
# until the next hour; it is a cheap query that usually finds nothing.
AUTOPAY_NOTIFY_POLL_SECONDS = 3600
AUTOPAY_DEBIT_POLL_SECONDS = 900

# Price-change emails. A minute rather than an hour: an admin who has
# just changed a price wants to see the telling start, and a customer
# who is about to pay more should hear from us as early as possible.
# Cheap enough to leave here — the query is one indexed lookup for rows
# with emails_started_at still null, and it finds nothing almost every
# time it runs.
PRICE_CHANGE_POLL_SECONDS = 60


def publish_due_scheduled_videos():
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        due_videos = (
            db.query(Video)
            .filter(Video.status == VideoStatus.scheduled, Video.scheduled_publish_at <= now)
            .all()
        )
        for video in due_videos:
            video.status = VideoStatus.published
            video.published_at = now
            db.commit()
            db.refresh(video)
            try:
                compute_and_store_embedding(video, db)  # best-effort, same as manual approve
            except Exception:
                logger.exception("compute_and_store_embedding failed for scheduled video %s", video.id)
            logger.info("Auto-published scheduled video %s (was due at %s)", video.id, video.scheduled_publish_at)
    except Exception:
        logger.exception("publish_due_scheduled_videos failed")
    finally:
        db.close()


_scheduler: BackgroundScheduler | None = None


def start_scheduler():
    global _scheduler
    if _scheduler is not None:
        return
    _scheduler = BackgroundScheduler(timezone="UTC")
    _scheduler.add_job(publish_due_scheduled_videos, "interval", seconds=POLL_INTERVAL_SECONDS, id="publish_due_scheduled_videos")
    # Hourly, not every minute: this is a "some time in the next few
    # days" message, and an hourly poll is 24 cheap queries a day instead
    # of 1,440. Runs once at startup too, so a container restarted inside
    # someone's reminder window still catches it.
    # The two halves of a UPI Autopay renewal. Both run once at startup
    # as well, so a container restarted inside someone's window still
    # catches it rather than waiting out the whole interval.
    _scheduler.add_job(
        notify_due_autopay_charges, "interval",
        seconds=AUTOPAY_NOTIFY_POLL_SECONDS,
        id="notify_due_autopay_charges",
        next_run_time=datetime.now(timezone.utc),
    )
    _scheduler.add_job(
        debit_notified_autopay_charges, "interval",
        seconds=AUTOPAY_DEBIT_POLL_SECONDS,
        id="debit_notified_autopay_charges",
        next_run_time=datetime.now(timezone.utc),
    )
    _scheduler.add_job(
        send_pending_price_change_notices, "interval",
        seconds=PRICE_CHANGE_POLL_SECONDS,
        id="send_pending_price_change_notices",
        next_run_time=datetime.now(timezone.utc),
    )
    _scheduler.start()
    logger.info(
        "Scheduler started — video auto-publish every %ss, autopay notices every %ss, "
        "autopay debits every %ss, price-change emails every %ss",
        POLL_INTERVAL_SECONDS, AUTOPAY_NOTIFY_POLL_SECONDS, AUTOPAY_DEBIT_POLL_SECONDS,
        PRICE_CHANGE_POLL_SECONDS,
    )


def stop_scheduler():
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
