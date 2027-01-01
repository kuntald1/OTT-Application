import enum
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import Column, String, DateTime, Date, Enum, Boolean, ForeignKey, Integer, Numeric, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID, JSONB, ARRAY
from sqlalchemy.orm import relationship

from app.database import Base


class AuthProvider(str, enum.Enum):
    local = "local"
    google = "google"
    facebook = "facebook"


class UserRole(str, enum.Enum):
    user = "user"
    content_creator = "content_creator"
    plays_organiser = "plays_organiser"


class User(Base):
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(255), nullable=False)
    email = Column(String(255), unique=True, nullable=False, index=True)

    # Set only for a sub-account created from a parent's Manage Profile
    # page (a "family account" sharing the parent's subscription — see
    # routers/sub_accounts.py). Null for every regular, self-registered
    # account. A sub-account can never itself have sub-accounts (no
    # nested chains) — enforced in routers/sub_accounts.py, not here.
    parent_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True)

    # Optional (null allowed — required only for India registrations, see
    # UserRegister). Unique when set: Postgres unique constraints allow
    # any number of NULLs, they only reject duplicate non-null values, so
    # this doesn't conflict with phone being optional for other countries.
    phone = Column(String(20), unique=True, nullable=True, index=True)

    # Null for users who only ever sign in via Google/Facebook
    hashed_password = Column(String(255), nullable=True)

    # Relative URL to the uploaded profile photo, e.g. "/api/uploads/profile_photos/<uuid>.jpg"
    # Null until the user uploads one.
    profile_photo_url = Column(String(500), nullable=True)
    # A Plays Organiser's studio cover/banner image — shown at the top
    # of their public video list (e.g. "Bohurupee — Plays"), above the
    # About sections. Null until they upload one; irrelevant for a
    # plain "user" role account.
    studio_cover_image_url = Column(String(500), nullable=True)
    country = Column(String(100), nullable=False, default="India")

    # Real per-user reward balance. 1 point = ₹1. Earned automatically on
    # successful payments (see RewardConfig below for the earn rate),
    # deducted automatically when redeemed at checkout. Starts at 0 for
    # everyone — no demo starting balance anymore.
    reward_points_balance = Column(Integer, nullable=False, default=0)

    auth_provider = Column(
        Enum(AuthProvider), nullable=False, default=AuthProvider.local
    )
    # The unique id Google/Facebook assigns this user (null for local accounts)
    provider_id = Column(String(255), nullable=True)

    role = Column(Enum(UserRole), nullable=False, default=UserRole.user)

    is_active = Column(Boolean, default=True, nullable=False)

    # Netflix-style single-session enforcement: set to a fresh random
    # value on every login/register, and embedded in that login's JWT
    # (the "sid" claim — see security.py). get_current_user rejects any
    # token whose "sid" no longer matches this column, which is what
    # actually signs the OLD device out the moment a NEW login happens
    # elsewhere on the same account. Null means "no session-pinning yet"
    # (accounts that haven't logged in since this was added) — treated
    # as unrestricted, not as a mismatch.
    active_session_token = Column(String(64), nullable=True)

    # Admin-toggled permission (see Admin > Users) — a Content Creator or
    # Plays Organiser can only create a live stream if this is True.
    # False by default: live streaming is opt-in per account, not
    # automatic just from having the right role.
    can_live_stream = Column(Boolean, default=False, nullable=False)

    # Password-reset flow: a random token is stored here (hashed values are
    # overkill for a short-lived, single-use link, but we still invalidate
    # it immediately after use and it expires on its own regardless).
    reset_token = Column(String(255), nullable=True, index=True)
    reset_token_expires = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class FamilyPin(Base):
    """The 4-digit Family PIN a PARENT account sets so its family accounts
    can be switched between ("Who's watching?", see routers/family.py).
    A sub-account can only get back into its parent by entering this PIN;
    the parent can enter any of its own sub-accounts without one.

    Deliberately its OWN table rather than columns on `users`:
    Base.metadata.create_all (main.py) only creates missing TABLES — it
    never adds columns to an existing one — so this new table appears by
    itself on the next startup, with no manual ALTER TABLE to remember on
    the production database. One row per parent; no row = no PIN set.
    The PIN is stored bcrypt-hashed, like passwords. A 4-digit PIN has
    only 10,000 possibilities, so the real protection is the lockout
    below (routers/family.py), not the hash.
    """
    __tablename__ = "family_pins"

    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), primary_key=True)
    pin_hash = Column(String(255), nullable=False)
    # Wrong PINs since the last success/lock; reaching the limit sets
    # locked_until (and resets this to 0).
    failed_attempts = Column(Integer, nullable=False, default=0)
    locked_until = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class UserDemographics(Base):
    """Date of birth and city — collected for city/age-group revenue
    reporting (Admin > Revenue Sharing). NOT stored on `users` for the same
    reason as FamilyPin: Base.metadata.create_all only creates missing
    TABLES, never adds columns to an existing one, so this table appears by
    itself on the next startup with no manual ALTER TABLE. One row per user;
    no row = not collected (shows as "Unknown" in reports).

    Who has a row here, and when a row is created:
      - Main accounts: a row with date_of_birth + city is created AT
        registration (see routers/auth.py) — under-18 is rejected there (see
        auth.MIN_REGISTRATION_AGE), so a main-account row always means an
        adult, and is_declared_minor is always False for them.
      - Sub-accounts: the parent declares, when CREATING the sub-account
        (routers/sub_accounts.py), whether it's for someone under 18. A row
        is created immediately either way, so this table is the single
        source of truth for "is this account a declared minor":
          * declared an ADULT (is_declared_minor=False): date_of_birth/city
            start NULL — the app prompts that sub-account, on its OWN first
            login, to fill them in itself (self-declared, its own consent).
          * declared a MINOR (is_declared_minor=True): date_of_birth/city
            stay NULL forever — never asked, never editable — set once at
            creation and enforced server-side, not just hidden in the UI.
      No row at all only happens for accounts created before this feature
      shipped; they show as "Unknown" in reports until they complete a
      one-time profile prompt (main accounts only — pre-existing sub-accounts
      are treated as declared minors until their parent says otherwise, the
      safe default).
    date_of_birth and city are used only to compute age group and city for
    aggregated reports — never shown to other users, never used to target
    ads (see the analytics report itself for the minimum-group-size rule).
    """
    __tablename__ = "user_demographics"

    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), primary_key=True)
    date_of_birth = Column(Date, nullable=True)
    # India-only city list at launch (Admin decision, Sept 2026) — a free-text
    # "Other" value from the picker is still stored as plain text here, not
    # validated against the list, so it survives the list changing later.
    city = Column(String(120), nullable=True)
    # Gender was retired (Admin decision, Sept 2026) — no longer collected,
    # requested, or returned anywhere. Deliberately NOT dropping the column
    # here: if it was already created on the production database, a handful
    # of accounts may have a value in it already, and a plain model-field
    # removal (unlike ALTER TABLE ADD COLUMN) needs no migration either way
    # — the column, if it exists, is simply never read or written from here
    # on. No action needed on the production database.
    is_declared_minor = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class TicketStatus(str, enum.Enum):
    open = "Open"
    in_progress = "In Progress"
    resolved = "Resolved"
    closed = "Closed"


class TicketSource(str, enum.Enum):
    message = "message"       # Help Center > Message tab — quick, informal contact
    complaint = "complaint"   # Help Center > Complain tab — formal, tracked issue


class Ticket(Base):
    __tablename__ = "tickets"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)

    # Human-friendly ticket number shown to the user, e.g. "TCK-482913" —
    # separate from the internal UUID primary key.
    ticket_number = Column(String(20), unique=True, nullable=False, index=True)

    subject = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(Enum(TicketStatus), nullable=False, default=TicketStatus.open)

    # Distinguishes Help Center's two async channels (Message vs Complain)
    # so Admin > Help Center can tell them apart at a glance — both land
    # in the exact same table/workflow otherwise. Defaults to "complaint"
    # for backward compatibility with rows created before this column
    # existed (all of which came from the Complain tab).
    source = Column(Enum(TicketSource), nullable=False, default=TicketSource.complaint)

    # Optional screenshot/photo the person attaches when filing —
    # e.g. proof of a billing issue or a broken-video screenshot.
    image_url = Column(String(500), nullable=True)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class Subscription(Base):
    __tablename__ = "subscriptions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)

    plan_name = Column(String(50), nullable=False)  # "Play" | "Archive" | "Both"
    duration_label = Column(String(50), nullable=False)  # "1 Month" | "6 Months" | "1 Year"
    screens = Column(Integer, nullable=False, default=1)
    price = Column(Numeric(10, 2), nullable=False)
    currency = Column(String(3), nullable=False, default="INR")

    is_active = Column(Boolean, nullable=False, default=True)
    started_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    expires_at = Column(DateTime(timezone=True), nullable=False)


class Menu(Base):
    """Site navigation, admin-editable. Top-level items (Plays, Archive,
    Category, Ticketing, ...) have parent_menu_id = NULL. Sub-menu items
    (the Category dropdown's Bengali Theatre, Drama, ...) have
    parent_menu_id pointing at the "Category" menu's id.

    `view` and `category_param` map to the frontend's existing router
    concepts (App.jsx's route.view, and CategoryPage's initialCategory) —
    the frontend builds its own tree from this flat list using
    parent_menu_id, it does not come pre-nested from the API.
    """
    __tablename__ = "menus"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    label = Column(String(100), nullable=False)

    # Matches a route.view value in App.jsx (e.g. "hero", "accordion",
    # "mylist", "community", "theater", "category"). Null for a menu item
    # that's purely a dropdown trigger with no direct destination of its
    # own (e.g. "Category").
    view = Column(String(50), nullable=True)

    # Only set on sub-menu items whose view is "category" — the specific
    # category name to filter by (e.g. "Bengali Theatre").
    category_param = Column(String(100), nullable=True)

    parent_menu_id = Column(UUID(as_uuid=True), ForeignKey("menus.id"), nullable=True, index=True)

    requires_auth = Column(Boolean, nullable=False, default=False)
    display_order = Column(Integer, nullable=False, default=0)
    is_active = Column(Boolean, nullable=False, default=True)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class SubscriptionPlan(Base):
    """Master catalog of subscription plans (Play / Archive / Both today),
    admin-editable. This is the plan DEFINITION — separate from the
    `Subscription` table above, which records what a specific user actually
    activated.
    """
    __tablename__ = "subscription_plans"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(50), nullable=False, unique=True)  # "Play" | "Archive" | "Both"
    tagline = Column(String(255), nullable=True)

    base_price = Column(Numeric(10, 2), nullable=False)
    per_extra_screen = Column(Numeric(10, 2), nullable=False, default=0)

    # Explicit USD pricing — set directly by the admin, NOT computed from
    # base_price via an exchange rate. This lets pricing outside India be
    # deliberately chosen (e.g. rounded to a market-appropriate $ price)
    # rather than always being a mechanical INR/rate conversion.
    base_price_usd = Column(Numeric(10, 2), nullable=False, default=0)
    per_extra_screen_usd = Column(Numeric(10, 2), nullable=False, default=0)

    # List of feature bullet strings, e.g. ["Unlimited access to all Play content", ...]
    features = Column(JSONB, nullable=False, default=list)

    # Content access this plan grants — replaces the old convention of
    # inferring access from the literal strings "Play"/"Archive"/"Both"
    # in the plan's name (see routers/videos.py's _has_active_subscription_
    # for_section), so an admin can freely rename or add plans without
    # breaking what they unlock. "Both" is simply grants_play=grants_archive=True.
    grants_play = Column(Boolean, nullable=False, default=False)
    grants_archive = Column(Boolean, nullable=False, default=False)

    highlighted = Column(Boolean, nullable=False, default=False)  # shows "Best Value" badge
    display_order = Column(Integer, nullable=False, default=0)
    is_active = Column(Boolean, nullable=False, default=True)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class SubscriptionDuration(Base):
    """Admin-editable billing-cycle options (1 Month, 6 Months -10%, ...)
    shown on the Subscription page's duration picker — previously a
    hardcoded array on both the frontend and backend.
    """
    __tablename__ = "subscription_durations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    label = Column(String(50), nullable=False, unique=True)  # "1 Month", "6 Months", ...
    months = Column(Integer, nullable=False)
    discount_percent = Column(Numeric(5, 2), nullable=False, default=0)  # e.g. 10 for "-10%"
    display_order = Column(Integer, nullable=False, default=0)
    is_active = Column(Boolean, nullable=False, default=True)



class PaymentStatus(str, enum.Enum):
    created = "created"
    paid = "paid"
    failed = "failed"


class PaymentGateway(str, enum.Enum):
    razorpay = "razorpay"
    stripe = "stripe"


class Payment(Base):
    """One row per checkout attempt. Created in "created" status when the
    checkout starts, updated to "paid" or "failed" once the gateway
    confirms the outcome. Phase 2 (Razorpay/Stripe integration) will add
    the endpoints that actually write to this table — for now it exists so
    the Subscription details page has a real (empty) source to read from.
    """
    __tablename__ = "payments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    subscription_id = Column(UUID(as_uuid=True), ForeignKey("subscriptions.id"), nullable=True)

    gateway = Column(Enum(PaymentGateway), nullable=False)
    gateway_order_id = Column(String(255), nullable=True)
    gateway_payment_id = Column(String(255), nullable=True)

    plan_name = Column(String(50), nullable=False)
    duration_label = Column(String(50), nullable=False, default="1 Month")
    screens = Column(Integer, nullable=False, default=1)
    base_amount = Column(Numeric(10, 2), nullable=False)
    tax_amount = Column(Numeric(10, 2), nullable=False, default=0)
    total_amount = Column(Numeric(10, 2), nullable=False)
    reward_points_used = Column(Integer, nullable=False, default=0)
    currency = Column(String(3), nullable=False, default="INR")

    status = Column(Enum(PaymentStatus), nullable=False, default=PaymentStatus.created)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class AutopaySubscription(Base):
    """A UPI Autopay (recurring) Razorpay subscription — one row per
    auto-renew setup attempt. Deliberately its OWN table rather than columns
    on `subscriptions`/`payments`: Base.metadata.create_all only creates
    missing TABLES, never adds columns, so this table appears by itself on
    the next startup with no manual ALTER TABLE (same reason as FamilyPin).

    The amounts are FIXED at signup (plan price + GST at that moment) because
    a Razorpay Plan has one fixed amount — later admin price or GST changes
    do not affect an existing auto-renew until the customer sets it up again.

    status: "created" (checkout opened, not yet authorised) | "active" |
    "halted" (Razorpay gave up after failed charges) | "cancelled" |
    "completed" (all billing cycles used). `subscription_id` points at the
    ONE `subscriptions` row that every renewal extends.
    """
    __tablename__ = "autopay_subscriptions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    subscription_id = Column(UUID(as_uuid=True), ForeignKey("subscriptions.id"), nullable=True)

    razorpay_plan_id = Column(String(100), nullable=False)
    razorpay_subscription_id = Column(String(100), nullable=False, unique=True, index=True)

    plan_name = Column(String(50), nullable=False)
    duration_label = Column(String(50), nullable=False)
    screens = Column(Integer, nullable=False, default=1)
    base_amount = Column(Numeric(10, 2), nullable=False)
    tax_amount = Column(Numeric(10, 2), nullable=False, default=0)
    total_amount = Column(Numeric(10, 2), nullable=False)

    status = Column(String(20), nullable=False, default="created")
    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    cancelled_at = Column(DateTime(timezone=True), nullable=True)


class AutopayRenewalReminder(Base):
    """One row per "we warned you about this charge" message.

    Its only job is to stop the reminder going out twice. The scheduler
    polls, so without a record of what has been sent, a customer whose
    renewal is three days away would be told again on every single poll.

    A row here rather than a `reminder_sent_at` column on
    autopay_subscriptions for the usual reason in this codebase:
    Base.metadata.create_all creates missing TABLES but never adds
    COLUMNS, so a new table appears by itself on the next startup while a
    new column would need a hand-written ALTER TABLE on the live
    database. It also leaves an audit trail of what was sent and when,
    which is exactly what you want in front of you during a chargeback.

    The unique constraint is the real guard: two workers polling at the
    same moment can both decide a reminder is due, and the second insert
    then fails instead of sending a duplicate.
    """
    __tablename__ = "autopay_renewal_reminders"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    autopay_id = Column(UUID(as_uuid=True), ForeignKey("autopay_subscriptions.id"), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    # The charge date this reminder was about. Part of the key, so the
    # NEXT cycle's reminder is a different row and still gets sent.
    renewal_at = Column(DateTime(timezone=True), nullable=False)
    sent_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        UniqueConstraint("autopay_id", "renewal_at", name="uq_autopay_reminder_per_renewal"),
    )


class TaxConfig(Base):
    """Single-row table holding the current GST rate. Admin-editable
    (update the one row) — the checkout flow always reads the latest value,
    so changing it here takes effect on the next checkout with no
    redeploy needed.
    """
    __tablename__ = "tax_config"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    gst_percent = Column(Numeric(5, 2), nullable=False, default=18)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class Blog(Base):
    """Blog posts. Written by an admin, or submitted by a site member
    and published only once an admin approves it.

    is_published stays the single answer to "does the public see this?".
    Every existing query filters on it and none of them had to change:
    `status` sits alongside and says WHY, which is what the author and
    the review queue need.

        status      is_published
        pending     False         waiting for an admin
        published   True          live
        rejected    False         turned down, review_note says why

    A draft an admin prepares without publishing is still just
    is_published=False with the default status — it never entered the
    submission flow, so it is nobody's pending item.

    Needs, on the live database:
      ALTER TABLE blogs ADD COLUMN status VARCHAR(20) NOT NULL DEFAULT 'published';
      ALTER TABLE blogs ADD COLUMN submitted_by_user_id UUID NULL REFERENCES users(id);
      ALTER TABLE blogs ADD COLUMN review_note TEXT NULL;
      ALTER TABLE blogs ADD COLUMN reviewed_at TIMESTAMPTZ NULL;
    create_all() adds missing TABLES but never missing COLUMNS, so these
    four are hand-run — same as admin_users.linked_user_id below.
    """
    __tablename__ = "blogs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title = Column(String(255), nullable=False)
    excerpt = Column(String(500), nullable=False)
    body = Column(Text, nullable=False)
    author_name = Column(String(100), nullable=False, default="theomy Team")
    cover_image_url = Column(String(500), nullable=True)

    is_published = Column(Boolean, nullable=False, default=True)
    published_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    # "published" is the default so that every post written before this
    # existed — all of them admin-written and already live — reads as
    # published rather than appearing in the review queue on day one.
    status = Column(String(20), nullable=False, default="published")
    # Who submitted it. NULL means an admin wrote it in the panel, which
    # is also how the notifier knows there is nobody to write back to.
    submitted_by_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True)
    # Why it was rejected, in the admin's own words — sent to the author
    # and kept, so "why was mine turned down?" has an answer on file.
    review_note = Column(Text, nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)


class BlogComment(Base):
    """One row per comment on a blog post. Visible to everyone on the
    public post; admin can see every comment across every post in one
    place for moderation, and can edit or delete any of them (see
    admin_blogs.py) — the commenting user themselves can also delete
    their own (not edit, to keep a comment's history honest once
    others may have replied to/read it — same reasoning as most
    platforms only allowing delete, not edit, on a public comment).

    Exactly one of user_id / admin_id is set — admin and public-site
    accounts are separate tables (see AdminUser's docstring), so a
    comment made by an admin (from the admin panel's own Like/Comment
    UI) records admin_id instead of user_id.
    """
    __tablename__ = "blog_comments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    blog_id = Column(UUID(as_uuid=True), ForeignKey("blogs.id"), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True)
    admin_id = Column(UUID(as_uuid=True), ForeignKey("admin_users.id"), nullable=True, index=True)
    content = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class BlogLike(Base):
    """One row per (user-or-admin, blog) like. A unique constraint
    only on (blog_id, user_id) can't also cover the admin case
    cleanly with a single constraint (user_id is null for
    admin-authored likes), so uniqueness for admin likes is enforced
    in application code instead (see admin_blogs.py's toggle handler).
    """
    __tablename__ = "blog_likes"
    __table_args__ = (UniqueConstraint("blog_id", "user_id", name="uq_blog_like_per_user"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    blog_id = Column(UUID(as_uuid=True), ForeignKey("blogs.id"), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True)
    admin_id = Column(UUID(as_uuid=True), ForeignKey("admin_users.id"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class CommunityRoom(Base):
    """A discussion room within Community. Exactly one of
    created_by_user_id / created_by_admin_id is set — admin and
    public-site accounts are separate login systems (see AdminUser's
    docstring), so a room created from the admin panel records
    created_by_admin_id instead.
    """
    __tablename__ = "community_rooms"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title = Column(String(255), nullable=False)
    created_by_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_by_admin_id = Column(UUID(as_uuid=True), ForeignKey("admin_users.id"), nullable=True)
    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class RoomPost(Base):
    __tablename__ = "room_posts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    room_id = Column(UUID(as_uuid=True), ForeignKey("community_rooms.id"), nullable=False, index=True)
    author_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    author_admin_id = Column(UUID(as_uuid=True), ForeignKey("admin_users.id"), nullable=True)
    text = Column(Text, nullable=False)
    # Relative URL, e.g. "/api/uploads/room_posts/<uuid>.jpg" — null if no
    # image attached. Video attachments aren't supported yet.
    image_url = Column(String(500), nullable=True)
    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class PostReply(Base):
    __tablename__ = "post_replies"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    post_id = Column(UUID(as_uuid=True), ForeignKey("room_posts.id"), nullable=False, index=True)
    author_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    text = Column(Text, nullable=False)
    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class PostLike(Base):
    """One row per (post, user) — existence of a row means that user likes
    that post. Toggling a like creates/deletes the row, which is how we
    get an accurate per-user like state instead of the old local-only
    _liked flag that any browser tab could fake.
    """
    __tablename__ = "post_likes"
    __table_args__ = (UniqueConstraint("post_id", "user_id", name="uq_post_user_like"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    post_id = Column(UUID(as_uuid=True), ForeignKey("room_posts.id"), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class Donation(Base):
    """One-time donations to a Plays Organiser. Uses the same
    created/paid/failed status flow and gateway as Payment, but is kept as
    a separate table since a donation isn't tied to a subscription plan.
    """
    __tablename__ = "donations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    donor_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    organiser_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)

    amount = Column(Numeric(10, 2), nullable=False)
    currency = Column(String(3), nullable=False, default="INR")

    gateway = Column(Enum(PaymentGateway), nullable=False)
    gateway_order_id = Column(String(255), nullable=True)
    gateway_payment_id = Column(String(255), nullable=True)

    status = Column(Enum(PaymentStatus), nullable=False, default=PaymentStatus.created)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class RevenueRateConfig(Base):
    """Single-row table holding the current creator revenue-share rate.
    Stored in PAISA per minute (integer) — never as a rupee decimal — so
    there's no floating-point ambiguity about the unit. 7 paisa/min is
    stored as 7; ₹1/min is stored as 100. Always divide by 100 to get
    rupees when displaying.

    rate_paisa_per_minute is only the FALLBACK rate — used when a video
    has no VideoRevenueTier rows of its own (uploader didn't set custom
    tiers at upload time). A video with tiers always uses its own tiers
    first (see routers/watch.py's _compute_gross_revenue_paisa).

    platform_commission_percent is theomy's cut of whatever gross
    revenue a view generates, taken BEFORE crediting the creator —
    e.g. 20 means the creator keeps 80% of the tier-calculated amount.
    Same admin-editable-via-SQL pattern as every other config table
    here; no admin panel UI edits this yet.
    """
    __tablename__ = "revenue_rate_config"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    rate_paisa_per_minute = Column(Integer, nullable=False, default=7)
    platform_commission_percent = Column(Numeric(5, 2), nullable=False, default=20)
    # Revenue-sharing cap per user per video, as a multiple of the video's
    # total duration (client decision, Nov 2026: 3). Repeat viewing counts
    # until total view minutes reach multiplier x duration; after that
    # further viewing earns nothing. Editable via SQL, no redeploy.
    max_view_multiplier = Column(Numeric(4, 2), nullable=False, default=3, server_default="3")
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class VideoWatchRecord(Base):
    """Phase 3, revised — one row per (user, video) pair, tracking the
    UNION of timeline ranges a viewer has genuinely, continuously
    watched (e.g. [[0,120],[270,400]]), not a single "longest session"
    number. Re-watching an already-covered stretch credits nothing;
    only the portion of a newly-reported [start,end] segment that
    wasn't already in the union is new. This is what actually makes
    "watch from 4:30 to 8:30 today, then 0:00 to 8:30 tomorrow" credit
    exactly the [0:00,4:30) portion on day two, not the full replay —
    confirmed against a client walkthrough with worked examples.

    watched_ranges is the source of truth (JSONB list of [start, end]
    second pairs, always kept merged/sorted/non-overlapping — see
    _merge_watched_range in watch.py). max_session_seconds is kept
    only as a legacy display figure (total covered seconds) for any
    old code/reports still reading it; it no longer drives crediting.

    gross_revenue_paisa is the tier-calculated amount for the TOTAL
    covered seconds across all ranges, recomputed fresh each merge.
    creator_credited_paisa is what's actually been added to
    CreatorEarnings so far — always <= gross_revenue_paisa (gross
    minus RevenueRateConfig.platform_commission_percent). Kept as two
    running totals (rather than recomputed from scratch each read) so
    a heartbeat only ever credits the INCREMENTAL amount when total
    coverage grows, never double-credits.
    """
    __tablename__ = "video_watch_records"
    __table_args__ = (UniqueConstraint("user_id", "video_id", name="uq_user_video_watch_record"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=False, index=True)

    # List of [start_seconds, end_seconds] pairs (floats), always kept
    # merged into the fewest possible non-overlapping, sorted ranges.
    watched_ranges = Column(JSONB, nullable=False, default=list)
    # DEPRECATED as the crediting driver — now just sum(end-start) over
    # watched_ranges, kept in sync as a convenience column for any
    # legacy display code. See class docstring.
    max_session_seconds = Column(Integer, nullable=False, default=0)
    # Total seconds this viewer has watched this video INCLUDING repeats,
    # capped at RevenueRateConfig.max_view_multiplier x video duration.
    # This is what revenue is calculated on (max_session_seconds is kept
    # equal to it so existing analytics screens show the same figure).
    total_watched_seconds = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    # The last continuous stretch the player reported, and when. Players resend
    # the same growing [start, end] each heartbeat, so only the growth counts.
    last_segment_start = Column(Numeric(12, 2), nullable=True)
    last_segment_end = Column(Numeric(12, 2), nullable=True)
    last_heartbeat_at = Column(DateTime(timezone=True), nullable=True)
    gross_revenue_paisa = Column(Integer, nullable=False, default=0)
    creator_credited_paisa = Column(Integer, nullable=False, default=0)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class WatchProgress(Base):
    """One row per (user, video) — where they last left off. This is
    the real data behind "Continue Watching" and "History".

    position_seconds is an APPROXIMATION, not a precise player
    timestamp — the Bunny embed is a cross-origin iframe with no
    postMessage wiring here (same honest limitation as the
    watch-heartbeat revenue engine, see routers/watch.py), so this is
    wall-clock elapsed time since Play was pressed, saved periodically.
    It's accurate for straight-through watching, less so if someone
    pauses for a long time without closing the player or seeks around.

    Resuming uses Bunny Stream's embed URL `t=<seconds>` start-time
    parameter — see routers/videos.py's _to_out, which appends it to
    embed_url whenever this row exists and playback isn't essentially
    finished.
    """
    __tablename__ = "watch_progress"
    __table_args__ = (UniqueConstraint("user_id", "video_id", name="uq_user_video_watch_progress"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=False, index=True)
    position_seconds = Column(Integer, nullable=False, default=0)

    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        index=True,
    )
    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class PlaybackSession(Base):
    """One row per (user, browser/device) currently watching something —
    the real enforcement behind the "screens" a subscription is priced
    for. session_token is generated once per browser and persisted in
    localStorage, so the same device reuses the same row across
    different videos/visits rather than spawning a new one each time.

    A session counts as ACTIVE only if last_heartbeat_at is recent
    (see routers/playback_sessions.py's ACTIVE_WINDOW_SECONDS) — closing
    a tab or losing connection lets the slot free itself automatically
    within that window, without needing an explicit "log out this
    device" action.
    """
    __tablename__ = "playback_sessions"
    __table_args__ = (UniqueConstraint("user_id", "session_token", name="uq_user_session_token"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    session_token = Column(String(100), nullable=False, index=True)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=True)

    last_heartbeat_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True
    )
    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class RevenueLedgerEntry(Base):
    """One row per moment a heartbeat actually credited a creator —
    i.e. every time VideoWatchRecord's high-water-mark grew and
    produced a positive delta. VideoWatchRecord alone only holds a
    running total per (user, video), which can't answer "how much
    revenue came in yesterday" or "which countries watched this video"
    — this ledger exists specifically to make those real, queryable
    (not estimated) analytics possible.

    viewer_country is copied from User.country at the moment of
    crediting — the account's registered country, NOT IP-based
    geolocation (theomy doesn't do IP geolocation). It's real data, just
    a proxy for "where the viewer is" rather than a precise location.
    """
    __tablename__ = "revenue_ledger_entries"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    creator_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True)

    viewer_country = Column(String(100), nullable=True)
    delta_gross_paisa = Column(Integer, nullable=False)
    delta_creator_paisa = Column(Integer, nullable=False)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True
    )


class WithdrawalStatus(str, enum.Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"
    paid = "paid"


class CreatorEarnings(Base):
    """One row per Content Creator / Plays Organiser — their running
    balance. All amounts in PAISA (integer), same precision reasoning as
    RevenueRateConfig. total_earned_paisa only ever grows (or is set by
    whoever's tracking real earnings once that exists); available_balance
    _paisa is what's left after withdrawal requests reserve/deduct funds.

    There is no automated process writing to this table yet — theomy has
    no real watch-time tracking. Rows here are seeded manually (SQL) for
    testing, or later by the admin panel / a real earnings pipeline.
    """
    __tablename__ = "creator_earnings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    creator_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, unique=True, index=True)
    total_earned_paisa = Column(Integer, nullable=False, default=0)
    available_balance_paisa = Column(Integer, nullable=False, default=0)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class WithdrawalRequest(Base):
    """A creator's request to cash out part of their available balance.
    Starts "pending" and stays that way until an admin acts on it — no
    admin panel exists yet, so for now that means updating this row's
    status directly in the database. When approved/rejected, funds should
    be adjusted in CreatorEarnings accordingly by whoever processes it
    (the future admin panel will do this as part of its workflow).
    """
    __tablename__ = "withdrawal_requests"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    creator_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    amount_paisa = Column(Integer, nullable=False)
    status = Column(Enum(WithdrawalStatus), nullable=False, default=WithdrawalStatus.pending)
    admin_note = Column(String(500), nullable=True)
    requested_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    processed_at = Column(DateTime(timezone=True), nullable=True)



class EnquiryStatus(str, enum.Enum):
    pending = "pending"
    reviewed = "reviewed"
    approved = "approved"
    rejected = "rejected"


class OrganiserRequestStatus(str, enum.Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class OrganiserRequest(Base):
    """A regular User's request to be upgraded to Plays Organiser —
    reachable from the profile dropdown's "Request as Organiser" link.
    On approval, the requester's User.role is changed to
    UserRole.plays_organiser and the link disappears from their
    dropdown going forward (the frontend checks GET
    /organiser-requests/mine's status). On rejection, the link stays
    available so they can submit again — rejection_reason is optional,
    matching event enquiries' same optional-reason pattern.
    """
    __tablename__ = "organiser_requests"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    subject = Column(String(255), nullable=False)
    group_name = Column(String(255), nullable=False)
    phone = Column(String(20), nullable=False)
    email = Column(String(255), nullable=False)
    remarks = Column(Text, nullable=True)
    status = Column(Enum(OrganiserRequestStatus), nullable=False, default=OrganiserRequestStatus.pending)
    rejection_reason = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    reviewed_at = Column(DateTime(timezone=True), nullable=True)


class DonationRegistrationStatus(str, enum.Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"
    disabled = "disabled"


class DonationRegistration(Base):
    """A Plays Organiser's request to register payout details so
    supporters can donate to them — reachable from the "Support a
    Plays Organiser" page's "Register for Donation" link, which only
    shows for accounts with role plays_organiser (see UserRole).

    Payout details are given as EITHER bank account + IFSC OR a QR
    code image, not necessarily both — both fields stay nullable and
    the submit endpoint validates that at least one form is present.
    disabled is a separate state from rejected: an admin can disable a
    previously-APPROVED registration later (e.g. suspicious activity)
    without it looking like the original submission was rejected.
    """
    __tablename__ = "donation_registrations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    group_name = Column(String(255), nullable=False)
    account_number = Column(String(50), nullable=True)
    ifsc_code = Column(String(20), nullable=True)
    qr_code_url = Column(String(500), nullable=True)
    document_url = Column(String(500), nullable=True)
    status = Column(Enum(DonationRegistrationStatus), nullable=False, default=DonationRegistrationStatus.pending)
    rejection_reason = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    reviewed_at = Column(DateTime(timezone=True), nullable=True)


class EventEnquiry(Base):
    """Event listing enquiry -- Content Creator / Plays Organiser only.
    Only becomes a real, publicly visible event once status='approved' --
    the Super Admin reviews these manually (no admin panel yet -- status
    changes via direct DB update for now, same pattern as
    WithdrawalRequest) and, if approved, the future public Events listing
    page filters on status='approved' to decide what's visible.

    event_category deliberately reuses the SAME category values as the
    site's existing Category menu (Bengali Theatre, Drama, Comedy,
    Musical Theatre, Classical Theatre, Experimental Theatre, Popular
    Shows) rather than free text, so a future public listing page can
    filter approved events by category using the exact same taxonomy
    already in use elsewhere on theomy.
    """
    __tablename__ = "event_enquiries"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    submitted_by_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)

    # Organisation & contact details
    org_name = Column(String(255), nullable=False)
    org_about = Column(Text, nullable=True)
    contact_person = Column(String(255), nullable=False)
    contact_email = Column(String(255), nullable=False)
    contact_phone = Column(String(20), nullable=False)

    # Event information
    event_title = Column(String(255), nullable=False)
    event_category = Column(String(100), nullable=False)
    event_description = Column(Text, nullable=True)
    proposed_date = Column(DateTime(timezone=True), nullable=False)
    proposed_time = Column(String(20), nullable=True)  # free-text, e.g. "7:00 PM"
    venue = Column(String(255), nullable=False)
    # 3:4 poster — shown on the public share link and, once approved, on
    # the Ticketing/Theater listing page.
    poster_image_url = Column(String(500), nullable=True)

    remarks = Column(Text, nullable=True)

    status = Column(Enum(EnquiryStatus), nullable=False, default=EnquiryStatus.pending)
    admin_note = Column(String(500), nullable=True)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class EventTicketTier(Base):
    """A single ticket category for an event enquiry, e.g. Normal ₹250 x40,
    Executive ₹300 x35, Premium ₹350 x25. Multiple rows per enquiry.
    """
    __tablename__ = "event_ticket_tiers"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    enquiry_id = Column(UUID(as_uuid=True), ForeignKey("event_enquiries.id"), nullable=False, index=True)
    tier_name = Column(String(100), nullable=False)  # e.g. "Normal", "Executive", "Premium"
    price = Column(Numeric(10, 2), nullable=False)
    quantity = Column(Integer, nullable=False)


class EventTicketBooking(Base):
    """One paid booking of one tier for one approved event.

    This is a ticket to a show people physically attend, which is why
    it is sold through Razorpay inside the mobile app as well as on the
    site: Google Play's billing requirement covers things consumed
    inside the app, not a seat in a hall.

    The tier's name and price are COPIED onto the booking rather than
    read through the foreign key, so changing a tier's price later, or
    deleting it, never rewrites what somebody already paid or what
    their ticket says.

    quantity is how many seats this one booking covers. Availability is
    tier.quantity minus the seats already taken — see
    routers/event_tickets.py, which counts paid bookings plus the very
    recent unpaid ones so two people can't both buy the last seat while
    one of them is still in the Razorpay window.

    booking_reference is what a person reads out ("THM-7Q4K2M"), and
    qr_token is the long random string behind the QR code shown at the
    door. They are separate on purpose: the reference may be shared
    over the phone, while the token is the thing that admits someone,
    and only the token is accepted at check-in.
    """
    __tablename__ = "event_ticket_bookings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    enquiry_id = Column(UUID(as_uuid=True), ForeignKey("event_enquiries.id"), nullable=False, index=True)
    tier_id = Column(UUID(as_uuid=True), ForeignKey("event_ticket_tiers.id"), nullable=False, index=True)

    tier_name = Column(String(100), nullable=False)
    unit_price = Column(Numeric(10, 2), nullable=False)
    quantity = Column(Integer, nullable=False)
    amount = Column(Numeric(10, 2), nullable=False)
    currency = Column(String(10), nullable=False, default="INR")

    booking_reference = Column(String(24), unique=True, nullable=True, index=True)
    qr_token = Column(String(64), unique=True, nullable=True, index=True)

    gateway = Column(Enum(PaymentGateway), nullable=False, default=PaymentGateway.razorpay)
    gateway_order_id = Column(String(255), nullable=True, index=True)
    gateway_payment_id = Column(String(255), nullable=True)
    status = Column(Enum(PaymentStatus), nullable=False, default=PaymentStatus.created, index=True)

    checked_in_at = Column(DateTime(timezone=True), nullable=True)
    checked_in_by_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)

    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class EventEnquiryAttachment(Base):
    __tablename__ = "event_enquiry_attachments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    enquiry_id = Column(UUID(as_uuid=True), ForeignKey("event_enquiries.id"), nullable=False, index=True)
    file_url = Column(String(500), nullable=False)
    original_filename = Column(String(255), nullable=False)
    uploaded_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class OtpPurpose(str, enum.Enum):
    registration = "registration"
    login = "login"


class OtpVerification(Base):
    """Short-lived WhatsApp OTP codes. India-only feature — phone-based
    registration/login verification for other countries isn't required
    (phone stays optional there), so this table is only ever written to
    for phone numbers tied to an India-country registration or an OTP
    login attempt.

    A new /otp/send call for the same phone+purpose invalidates any
    previous unconsumed code for that pair (is_verified stays False on
    the old row, but only the newest row is ever checked against, since
    lookups always take the most recent one).
    """
    __tablename__ = "otp_verifications"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    phone = Column(String(20), nullable=False, index=True)
    otp_code = Column(String(6), nullable=False)
    purpose = Column(Enum(OtpPurpose), nullable=False)
    is_verified = Column(Boolean, nullable=False, default=False)
    attempts = Column(Integer, nullable=False, default=0)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class EmailOtpVerification(Base):
    """Short-lived registration OTP codes sent by EMAIL. Replaces the
    WhatsApp/phone-based OTP for INDIA REGISTRATION only (Admin decision,
    Sept 2026) — phone is still collected and required for India accounts
    (see routers/auth.py's register()), but is no longer itself verified;
    the email address is verified instead. OTP LOGIN (routers/auth.py's
    login_with_otp, routers/otp.py's "/send" WhatsApp endpoint) is a
    separate, untouched feature and still uses OtpVerification/phone.

    Mirrors OtpVerification's shape and behaviour (lockout after 5 wrong
    tries, most-recent-row-wins lookup) but is its OWN table rather than an
    ALTER TABLE on the phone-based one — see FamilyPin's docstring for why
    that matters (no manual migration needed on the production database).
    """
    __tablename__ = "email_otp_verifications"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(255), nullable=False, index=True)
    otp_code = Column(String(6), nullable=False)
    purpose = Column(Enum(OtpPurpose), nullable=False)
    is_verified = Column(Boolean, nullable=False, default=False)
    attempts = Column(Integer, nullable=False, default=0)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ExchangeRateConfig(Base):
    """Single-row table holding the fixed INR-per-USD rate used to convert
    displayed/charged prices for non-India accounts. This is a fixed rate
    YOU set (not a live market feed) — update this row whenever you want
    to adjust it; the Subscription page always reads the latest value.
    """
    __tablename__ = "exchange_rate_config"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    inr_per_usd = Column(Numeric(10, 4), nullable=False, default=Decimal("83.5000"))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class RewardConfig(Base):
    """Single-row master table defining how many reward points get
    earned, as a percentage of the amount paid, and what one point is
    worth. Everything here is editable from Admin > Reward Points; see
    app/rewards.py for the arithmetic that reads it.

    One percentage per kind of purchase — subscription checkout, autopay
    renewal, pay-per-video, pay-per-stream, event ticket — so a rate can
    be changed (or set to 0 to stop earning) for one of them without
    touching the others. They all started life sharing
    subscription_reward_percent, which is why the migration defaults the
    new ones to the same 20.

    point_value_rupees — what ONE point is worth: 1 means 1 point = ₹1
    (how it has always worked), 0.1 means 10 points = ₹1, 0.25 means
    1 point = ₹0.25. It is the ₹ VALUE handed back that follows the
    percentage above; the number of points just follows from this.

    The Stripe/non-India path still doesn't earn points — points are
    ₹-denominated and Stripe checkout is currently paused.
    """
    __tablename__ = "reward_config"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    subscription_reward_percent = Column(Numeric(5, 2), nullable=False, default=20)
    autopay_reward_percent = Column(Numeric(5, 2), nullable=False, default=20)
    video_reward_percent = Column(Numeric(5, 2), nullable=False, default=20)
    live_stream_reward_percent = Column(Numeric(5, 2), nullable=False, default=20)
    # Ticket bookings never actually awarded points before Nov 2026, so
    # this starts at 0 now that the code reads it — an admin turns it on.
    ticket_reward_percent = Column(Numeric(5, 2), nullable=False, default=0)
    point_value_rupees = Column(Numeric(10, 4), nullable=False, default=1)

    # --- Refer & Earn ------------------------------------------------
    # Two-sided: when a referred person pays for their FIRST subscription,
    # the referrer gets referrer_reward_points and the new person gets
    # referred_reward_points. Flat point counts, not percentages — the
    # client specified them that way, and a referral has no payment of
    # its own to take a percentage of.
    #
    # referral_enabled is the kill switch: off, no new code is handed out
    # and no claim is accepted, while referrals already earned stay as
    # they are.
    #
    # referral_code_validity_days is how long a shared code stays usable.
    # It applies when the code is ISSUED, so changing it never shortens a
    # code someone is already circulating.
    referral_enabled = Column(Boolean, nullable=False, default=True)
    referrer_reward_points = Column(Integer, nullable=False, default=25)
    referred_reward_points = Column(Integer, nullable=False, default=25)
    referral_code_validity_days = Column(Integer, nullable=False, default=30)

    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class BrandingConfig(Base):
    """Single-row master table for the site's own marks — currently the
    logo in the header. Edited from Admin > Branding.

    A new TABLE rather than a column on an existing config row, for the
    reason this codebase always takes that route: create_all() makes a
    missing table by itself on startup, while a missing COLUMN needs a
    hand-run ALTER TABLE against the live database.

    logo_url NULL or empty means the built-in mark, and that is the
    fallback at every layer — the API returns null, the header renders
    the original icon, and an uploaded file that later goes missing
    shows the icon again rather than a broken image. The site must look
    right on a database that has never been touched by this feature,
    because that is exactly what it looks like the moment it deploys.
    """
    __tablename__ = "branding_config"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    logo_url = Column(String(500), nullable=True)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class AgeRestrictionConfig(Base):
    """Single-row master table deciding which age ratings an under-18
    profile may NOT watch. Edited from Admin > Age Restriction; read by
    app/age_gate.py, which is the only place the rule is applied.

    Why a settings row rather than a constant: the client asked for this
    to be changeable from the admin panel, so the certification policy
    can move (a new rating, a stricter line for minors) without a code
    change or a deploy.

    enabled is the master switch. Turned off — or if this row has never
    been seeded — every viewer sees exactly what they saw before this
    feature shipped. That is deliberately the safe failure mode: a
    half-finished deploy under-restricts rather than locking paying
    adults out of content they can already watch.

    restricted_ratings is a comma-separated list of AgeRating VALUES
    ("UA16+,A"), not ids. A value here that no longer exists as a rating
    is simply ignored, so retiring a rating can never orphan this row.

    WHO COUNTS AS UNDER-18 is not stored here. Main accounts are 18+ by
    registration (auth.MIN_REGISTRATION_AGE), so only family
    sub-accounts can be minors, and UserDemographics.is_declared_minor
    is the single source of truth for that — see age_gate.is_minor_viewer.
    """
    __tablename__ = "age_restriction_config"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    enabled = Column(Boolean, nullable=False, default=True)
    restricted_ratings = Column(String(200), nullable=False, default="UA16+,A")
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ReferralCode(Base):
    """One shareable Refer & Earn code, belonging to one user.

    A user holds at most one ACTIVE code at a time. When it expires they
    are handed a new one instead of the old row being changed, so a code
    that was already pasted into a WhatsApp message can still be traced
    back to its owner long after it stopped working.
    """
    __tablename__ = "referral_codes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    code = Column(String(16), unique=True, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    expires_at = Column(DateTime(timezone=True), nullable=False)


class Referral(Base):
    """One referred account, and where that referral stands.

    referred_user_id is UNIQUE: an account can be referred once, ever.
    That single database constraint is what actually enforces "each
    referral can generate rewards only once" — two claim requests
    arriving together can't both win, which no amount of checking in
    Python could guarantee on its own.

    status:
      registered — the account exists, nobody has been paid yet
      rewarded   — the first subscription was paid and both sides credited
    """
    __tablename__ = "referrals"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    referrer_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    referred_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), unique=True, nullable=False)
    referral_code_id = Column(UUID(as_uuid=True), ForeignKey("referral_codes.id"), nullable=True)
    code = Column(String(16), nullable=False)
    status = Column(String(20), nullable=False, default="registered")
    registered_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    subscribed_at = Column(DateTime(timezone=True), nullable=True)
    referrer_points_awarded = Column(Integer, nullable=False, default=0)
    referred_points_awarded = Column(Integer, nullable=False, default=0)
    payment_id = Column(UUID(as_uuid=True), nullable=True)


class ReferralInvite(Base):
    """One invite actually sent — by a customer from their Refer & Earn
    page, or by an admin from Admin > Referrals.

    It does two jobs: it is what the daily send limit counts (so one
    account can't use theomy to bulk-message strangers), and it is the
    record of who was invited, which the admin's referral page shows.
    """
    __tablename__ = "referral_invites"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    referral_code_id = Column(UUID(as_uuid=True), ForeignKey("referral_codes.id"), nullable=True)
    code = Column(String(16), nullable=False, index=True)
    # Exactly one of these is set.
    sent_by_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True)
    sent_by_admin_id = Column(UUID(as_uuid=True), nullable=True)
    channel = Column(String(10), nullable=False)       # email | whatsapp
    destination = Column(String(255), nullable=False)
    status = Column(String(20), nullable=False, default="sent")
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class RewardTransaction(Base):
    """A line per movement of reward points, with where it came from.

    users.reward_points_balance is still the live balance and the only
    thing checkout reads — this table is the record of how that number
    got there, which is what makes "earned by referring" and "earned by
    subscribing" separable at all.

    points is signed: positive earned, negative spent. source is one of
    subscription / autopay / video / live_stream / ticket /
    referral_referrer / referral_referred / redeemed.
    """
    __tablename__ = "reward_transactions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    points = Column(Integer, nullable=False)
    source = Column(String(32), nullable=False)
    # What was paid, for an earning line — kept so a rate change later
    # doesn't make an old line impossible to explain.
    amount_rupees = Column(Numeric(10, 2), nullable=True)
    # The payment / purchase / booking this line came from, if any.
    reference_id = Column(UUID(as_uuid=True), nullable=True)
    note = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class AdminRole(str, enum.Enum):
    superadmin = "superadmin"
    admin = "admin"
    # A Plays Organiser who was also given access to /admin (Admin > User
    # Management > Create organiser > "Give access to Admin Portal"). Unlike
    # `admin`, its menus come from the ROLE (admin_role_menus below), never
    # from a per-account list, and every admin API call it makes is denied
    # unless a granted menu covers it (deps.get_current_admin). Adding this
    # value to an existing database needs:
    #   ALTER TYPE adminrole ADD VALUE IF NOT EXISTS 'plays_organiser';
    plays_organiser = "plays_organiser"


class AdminRoleMenu(Base):
    """Role-based admin menu permission (Admin decision, Sept 2026): which
    /admin menus every account of a given role can see — one shared set per
    role, edited in one place (Admin Accounts > Role permissions), NOT per
    account. Currently only the plays_organiser role uses this; `admin`
    accounts keep their per-account Manage Permissions list
    (AdminUser.allowed_menu_keys) exactly as before. A role with no rows
    here has no menus at all (deny by default).
    """
    __tablename__ = "admin_role_menus"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    role = Column(String(50), nullable=False, index=True)
    menu_key = Column(String(80), nullable=False)

    __table_args__ = (UniqueConstraint("role", "menu_key", name="uq_admin_role_menu"),)


class AdminUser(Base):
    """Staff/admin accounts — deliberately a SEPARATE table from `users`,
    not another role value on the customer User model. This means an
    admin's JWT and a regular user's JWT are naturally isolated from each
    other: each auth dependency queries its own table, so a token issued
    for one can never resolve to an account in the other, even by
    accident.

    superadmin — full access: manage other admin accounts, edit
    config/rate tables (tax, revenue share, exchange rate, rewards).
    admin — day-to-day operational access: approve/reject event
    enquiries, process withdrawal requests, etc. Cannot manage other
    admin accounts or touch financial config.

    No public registration endpoint exists for this table — the first
    superadmin is created via a one-time script (see app/create_admin.py),
    and every admin account after that is created by an existing
    superadmin through the admin panel itself.
    """
    __tablename__ = "admin_users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(255), nullable=False)
    email = Column(String(255), unique=True, nullable=False, index=True)
    hashed_password = Column(String(255), nullable=False)
    role = Column(Enum(AdminRole), nullable=False, default=AdminRole.admin)
    is_active = Column(Boolean, nullable=False, default=True)
    # Per-admin menu visibility, for role=admin accounts only — a
    # superadmin ignores this entirely and always sees every menu.
    # NULL (the default, including every admin created before this
    # feature existed) means "unrestricted" — sees every menu an
    # ordinary admin can, same as today — so rolling this out never
    # silently locks an existing admin out of anything; a superadmin
    # opts an admin INTO restriction by setting this to a specific
    # list via Admin Accounts > Manage Permissions. An empty list
    # (as opposed to NULL) means "no menus" — a deliberate, fully
    # locked-down account.
    allowed_menu_keys = Column(ARRAY(String), nullable=True)
    # plays_organiser only: the `users` row (role plays_organiser) whose
    # videos / revenue / withdrawals / event enquiries this admin login
    # works on. Set ONLY by the server (Create organiser + "Give admin
    # access" in User Management) — never by matching emails. NULL = an
    # admin-only account with no site account (it can open no organiser
    # page). Needs: ALTER TABLE admin_users ADD COLUMN linked_user_id UUID
    # NULL REFERENCES users(id);
    linked_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    # WhatsApp number for the alerts this account should receive — right
    # now, that a member has submitted a blog post for review. Optional:
    # an admin without one still gets the email, which is the channel
    # that always works. Set in Admin Accounts by a superadmin.
    # Needs: ALTER TABLE admin_users ADD COLUMN phone VARCHAR(20) NULL;
    phone = Column(String(20), nullable=True)
    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class AgeRating(str, enum.Enum):
    u = "U"
    ua7 = "UA7+"
    ua13 = "UA13+"
    ua16 = "UA16+"
    # 18+ / Adult (migration 2026-11-17). Shown to viewers as "18+"
    # rather than the bare "A" — see the frontend's AGE_RATING_LABELS.
    # Which ratings an under-18 profile may actually watch is NOT decided
    # here; it is a setting an admin edits (see AgeRestrictionConfig).
    a = "A"


class VideoSection(str, enum.Enum):
    play = "play"
    archive = "archive"
    # Live-stream-only option — a live event tagged "both" shows up on
    # BOTH the Play and Archive "Live Now" rows, regardless of which
    # section a viewer is browsing. VOD video uploads don't offer this
    # (their form is still Play/Archive only), so this value only ever
    # appears on LiveStream rows in practice.
    both = "both"


class VideoStatus(str, enum.Enum):
    pending = "pending"
    scheduled = "scheduled"  # approved, waiting for scheduled_publish_at to arrive
    published = "published"
    disabled = "disabled"  # approved once, hidden from public without deleting anything
    rejected = "rejected"


class VideoMonetization(str, enum.Enum):
    subscription_only = "subscription_only"
    pay_per_video = "pay_per_video"


class Video(Base):
    """Video Phase 1 — metadata, pricing, and the admin approval workflow
    only. No actual video FILE is stored yet — bunny_video_id stays null
    until Phase 2 wires in real Bunny Stream upload + HLS playback.

    A video only becomes visible on Play/Archive once status='published'
    — set by an admin (via direct SQL for now, same pattern as event
    enquiries and withdrawal requests, until the Admin Module grows an
    approval UI in a later phase).

    monetization_type='pay_per_video' means: even a subscriber must pay
    the video's own separate price to watch it — subscription is only
    the PREREQUISITE that unlocks the ability to buy pay-per-video
    content at all, never a free pass to it. A user with no subscription
    can't purchase pay-per-video content regardless of price.
    """
    __tablename__ = "videos"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # A video is uploaded by EITHER a Creator/Organiser account OR an
    # admin directly — exactly one of these two is set, never both.
    # Nullable because Admin accounts live in a completely separate
    # table (admin_users) from regular users, by design (see AdminUser
    # docstring) — a video can't have a single non-nullable FK that
    # covers both possible uploader types.
    uploaded_by_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True)
    uploaded_by_admin_id = Column(UUID(as_uuid=True), ForeignKey("admin_users.id"), nullable=True, index=True)

    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    section = Column(Enum(VideoSection), nullable=False)
    # Same taxonomy as the Event Enquiry category and the site's Category
    # menu (Bengali Theatre, Drama, Comedy, etc.) — kept as plain String
    # rather than a DB enum so the category list can be extended later
    # without a migration; validated against the shared list server-side.
    # DEPRECATED as of multi-category support — kept only so this column
    # (already populated on existing rows) doesn't need a destructive
    # migration. Auto-populated with categories[0] when at least one is
    # set, NULL when a Creator/Organiser submits with none (Admin adds
    # categories later — see MyVideoListPage.jsx). VideoCategory below
    # is the real source of truth now.
    category = Column(String(100), nullable=True)

    release_year = Column(Integer, nullable=False)
    # values_callable makes this store the actual human-readable value
    # (U, UA7+, UA13+...) rather than SQLAlchemy's default of the
    # internal Python enum name (u, ua7, ua13...) — critical here since
    # this column gets edited via raw SQL, and anyone typing 'UA16+'
    # directly should have it just work, not silently mismatch.
    age_rating = Column(Enum(AgeRating, values_callable=lambda x: [e.value for e in x]), nullable=False)
    # Comma-separated, e.g. "Bengali, English" — simple list, no per-item
    # attributes needed (unlike categories/cast/crew below), so a single
    # column is enough rather than a whole related table.
    languages = Column(String(255), nullable=True)
    # Custom poster image, uploaded separately from the video file itself
    # — distinct from Bunny's auto-grabbed thumbnail, since a real poster
    # is usually purpose-designed, not just a random video frame.
    poster_image_url = Column(String(500), nullable=True)

    # True = ads play during this video; False = ad-free. Can be toggled
    # by the uploader at any time — ads stop immediately once set False.
    has_ads = Column(Boolean, nullable=False, default=True)

    monetization_type = Column(Enum(VideoMonetization), nullable=False, default=VideoMonetization.subscription_only)

    status = Column(Enum(VideoStatus), nullable=False, default=VideoStatus.pending)
    admin_note = Column(String(500), nullable=True)

    # Filled in during Phase 2, once real Bunny Stream upload exists
    bunny_video_id = Column(String(255), nullable=True)
    # Set only once the TUS resumable upload actually finishes (client
    # called POST /confirm-upload) — NOT merely once bunny_video_id
    # exists. bunny_video_id is now assigned as soon as we reserve a
    # Bunny video object to hand out TUS credentials, well before any
    # bytes arrive (this is what lets an interrupted upload resume
    # against the same Bunny video). has_file must key off THIS field,
    # or a video with zero uploaded bytes would show as "uploaded".
    upload_confirmed_at = Column(DateTime(timezone=True), nullable=True)
    # A SEPARATE Bunny video upload (its own bunny_video_id), used only
    # for the silent hover-preview on video cards — never the same
    # asset as the real feature (bunny_video_id above). Never
    # ad-gated: has_ads/ad cue points only ever apply to the real
    # content, a trailer plays clean regardless of that setting.
    trailer_bunny_video_id = Column(String(255), nullable=True)
    # Subtitle text, stored directly as WebVTT — NOT hosted on Bunny.
    # theomy serves this itself (see GET /videos/{id}/subtitle.vtt) so
    # the native ad-enabled player can attach a real <track> element.
    # This only ever works for the native-player path (AdEnabledVideoPlayer);
    # the plain Bunny iframe embed (ad-free videos) has no subtitle
    # hook we control — Bunny owns that player entirely.
    subtitle_vtt_text = Column(Text, nullable=True)
    # Real runtime, fetched from Bunny once encoding finishes — never a
    # manually-typed value, since a Creator guessing/mistyping a runtime
    # would be less trustworthy than the actual file's real duration.
    # Stays null until Bunny reports a non-zero length; populated lazily
    # on read (see _to_out) rather than requiring a separate poll/webhook.
    duration_seconds = Column(Integer, nullable=True)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    published_at = Column(DateTime(timezone=True), nullable=True)
    # An absolute UTC instant (not a "local time" — the admin's local
    # date/time picker value is converted to UTC by the browser before
    # it's ever sent here) — when status is "scheduled", the
    # background scheduler (see app/scheduler.py) auto-publishes this
    # video once datetime.now(timezone.utc) reaches this value,
    # regardless of what timezone the server itself happens to run in.
    scheduled_publish_at = Column(DateTime(timezone=True), nullable=True)


class VideoPricing(Base):
    """Pay-Per-Video price — only present when Video.monetization_type is
    'pay_per_video'. Both currencies set explicitly by the uploader, same
    reasoning as subscription_plans.base_price_usd: not auto-converted,
    a deliberate price for each market.
    """
    __tablename__ = "video_pricing"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=False, unique=True)
    price_inr = Column(Numeric(10, 2), nullable=False)
    price_usd = Column(Numeric(10, 2), nullable=False)


class VideoRevenueTier(Base):
    """One row per view-length tier for a single video's revenue-share
    rate, e.g. 1-500 min => ₹1.50/min, 501-1500 => ₹1.00/min, etc. Set by
    the Content Creator / Plays Organiser at upload time, up to 5 tiers
    per video. max_minutes NULL means "and above" (an unbounded top
    tier, e.g. "1-unlimited => ₹1.20/min").

    Actual revenue calculation from real watch-time (Phase 3) will use
    these tiers together with the "max single-session view" rule
    confirmed earlier — not simply summing every session's minutes.
    """
    __tablename__ = "video_revenue_tiers"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=False, index=True)
    min_minutes = Column(Integer, nullable=False)
    max_minutes = Column(Integer, nullable=True)  # null = unbounded top tier
    rate_per_minute_inr = Column(Numeric(10, 2), nullable=False)


class VideoSubtitle(Base):
    """One row per subtitle language for a video — replaces the earlier
    single-language design (a lone subtitle_vtt_text column on Video,
    now unused/deprecated but left in place rather than dropped, since
    it may already hold data in production). Multiple rows per video
    are expected (English, Bengali, Hindi, etc.), each independently
    add/replace/delete-able. vtt_text is the converted WebVTT content,
    stored directly (see the old column's original docstring for why —
    not hosted on Bunny by default, though _sync_caption_to_bunny
    ALSO relays each one to Bunny's own native captions API so the
    plain iframe embed path gets them too).
    """
    __tablename__ = "video_subtitles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=False, index=True)
    language_code = Column(String(10), nullable=False)  # e.g. "en", "bn", "hi" — ISO 639-1 where possible
    language_label = Column(String(50), nullable=False)  # e.g. "English", "Bengali", "Hindi"
    vtt_text = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class VideoCategory(Base):
    """Multiple categories/genres per video (up to 3), e.g. "Bengali
    Theatre" + "Classical Theatre" — replaces the old single-category
    limitation. Video.category (singular) stays populated with
    categories[0] for backward compatibility, but this table is the
    real source of truth going forward.

    menu_id links this row to the actual Menu category row (see
    routers/admin_menus.py) — this is what makes a category rename
    propagate live to every video already tagged with it, instead of
    the video staying frozen on the name it had at upload time.
    `category` (plain text) is kept as a fallback display value for
    rows created before this link existed, or if the linked Menu row
    is later deleted; _to_out prefers the live Menu name via menu_id
    whenever it's present and still resolves.
    """
    __tablename__ = "video_categories"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=False, index=True)
    menu_id = Column(UUID(as_uuid=True), ForeignKey("menus.id"), nullable=True, index=True)
    category = Column(String(100), nullable=False)


class Person(Base):
    """A real, reusable profile for an actor/crew member — deliberately
    its OWN entity, not free text repeated on every video. The same
    person appearing in multiple videos should have ONE bio that stays
    consistent, not a separate copy per video that can drift out of sync.

    KNOWN LIMITATION (documented, not silently glossed over): there's no
    search/reuse step yet when adding cast/crew to a video — every entry
    currently creates a fresh Person row, even if that person already
    exists from an earlier video. A search-and-select step is a
    reasonable follow-up, not built in this pass.
    """
    __tablename__ = "people"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(255), nullable=False)
    photo_url = Column(String(500), nullable=True)
    occupation = Column(String(255), nullable=True)  # e.g. "Actor, Writer"
    date_of_birth = Column(DateTime(timezone=True), nullable=True)
    birthplace = Column(String(255), nullable=True)
    about = Column(Text, nullable=True)
    early_life = Column(Text, nullable=True)
    personal_life = Column(Text, nullable=True)
    debut_initial_years = Column(Text, nullable=True)
    breakthrough_beyond = Column(Text, nullable=True)
    recent_projects = Column(Text, nullable=True)
    # Same either/or ownership as Video — a Person profile created via
    # the Admin "Add Video" flow has no regular user account behind it.
    created_by_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_by_admin_id = Column(UUID(as_uuid=True), ForeignKey("admin_users.id"), nullable=True)
    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class VideoCast(Base):
    """One row per cast member, up to 10 per video. character_role is
    per-video (the same actor plays different characters in different
    productions) — everything else about who they are lives on Person.
    """
    __tablename__ = "video_cast"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=False, index=True)
    person_id = Column(UUID(as_uuid=True), ForeignKey("people.id"), nullable=False)
    character_role = Column(String(255), nullable=True)
    display_order = Column(Integer, nullable=False, default=0)


class VideoCrew(Base):
    """One row per crew member (Director, Writer, etc.), up to 5 per
    video. role is per-video free text (Director on one production,
    Writer on another) — everything else about who they are lives on
    Person.
    """
    __tablename__ = "video_crew"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=False, index=True)
    person_id = Column(UUID(as_uuid=True), ForeignKey("people.id"), nullable=False)
    role = Column(String(100), nullable=False)
    display_order = Column(Integer, nullable=False, default=0)


class MyListItem(Base):
    """A user's "My List" (saved-for-later) entries — deliberately NOT
    a strict FK to Video, because My List is shared across every
    section on theomy (Video Streaming, Movies, Theater, Archive), and
    most of those sections are still demo/static content with no real
    backend row behind them at all. Storing the exact card shape the
    frontend already uses (id/title/image/meta/section) instead of a
    video_id FK means this works identically for a real uploaded video
    and a demo card, with no special-casing either — the previous
    implementation kept this only in React state, so it vanished on
    every refresh/logout despite the "+" button looking like it saved
    something permanently.
    """
    __tablename__ = "my_list_items"
    __table_args__ = (UniqueConstraint("user_id", "item_id", name="uq_user_my_list_item"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    item_id = Column(String(255), nullable=False)  # the frontend card's own id, real or demo
    title = Column(String(255), nullable=False)
    image_url = Column(String(1000), nullable=True)
    meta = Column(String(255), nullable=True)
    section = Column(String(100), nullable=True)
    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class VideoEmbedding(Base):
    """One row per video — a Voyage AI embedding vector computed from
    the video's title + description + categories + cast/crew names,
    powering "More like this" and "Recommended for you" via cosine
    similarity. Stored as a plain JSON array of floats rather than
    using the pgvector Postgres extension — theomy's catalog is small
    enough that computing similarity in Python at request time is fine,
    and this avoids depending on a Postgres extension that may not be
    installed. Recomputed whenever a video is published/approved, or
    on demand via the admin "Recompute" action.
    """
    __tablename__ = "video_embeddings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=False, unique=True, index=True)
    vector_json = Column(Text, nullable=False)  # JSON-encoded list[float]
    model = Column(String(50), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class AnalyticsInsightCache(Base):
    """Single-row cache for the AI Insights box on the admin Analytics
    tab. Without this, every time an admin opens/refreshes that tab
    triggers a real Claude API call — real cost for something that
    doesn't need to be regenerated every single view, since the
    underlying revenue/performance numbers don't change second to
    second. See routers/admin_ai.py for the freshness-window logic
    (only regenerates if the cache is older than INSIGHT_CACHE_HOURS,
    or an admin explicitly forces a refresh).
    """
    __tablename__ = "analytics_insight_cache"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    insights = Column(Text, nullable=False)
    generated_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class AIConfig(Base):
    """Single-row table for AI-feature settings that should be
    admin-editable without a redeploy — same single-row pattern as
    RevenueRateConfig. Currently just the AI Insights cache duration;
    more AI-related settings can live here later without a new table.
    """
    __tablename__ = "ai_config"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    insight_cache_hours = Column(Integer, nullable=False, default=6)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class LiveStreamStatus(str, enum.Enum):
    idle = "idle"          # created, not broadcasting yet
    active = "active"      # currently receiving RTMP input, viewers can watch
    ended = "ended"        # broadcast finished (or manually ended/deleted)


class LiveStreamMonetization(str, enum.Enum):
    """How a live event is paid for — deliberately SEPARATE from
    LiveStream.section (which decides WHERE the event is listed: the
    Play page, the Archive page, or both). The two answer different
    questions, exactly as Video.monetization_type sits beside
    Video.section for on-demand content.

    subscription  — unlocked by whichever plan grants the event's
                    section (see routers/videos.py's
                    _has_active_subscription_for_section).
    pay_per_stream — a per-show ticket: unlocked only by a paid
                    LiveStreamPurchase row for this (user, event),
                    regardless of any subscription.
    """
    subscription = "subscription"
    pay_per_stream = "pay_per_stream"


class SpecialCategory(Base):
    """An admin-curated featured row (e.g. "Sunday Special") that shows
    at the very top of the Play and/or Archive page — above every
    other row (except Recommended for You / Continue Watching, which
    always come first — see VideoBrowsePage.jsx). visible_from/
    visible_to are now OPTIONAL: set both for a date-windowed special
    that disappears on its own after the end date; leave both null for
    a PERMANENT curated section (the "no Visible From/To" case a
    client specifically asked for, so plain category rows like
    "Drama"/"Popular Shows" could be replaced by hand-curated,
    manually-ordered ones instead of auto-generated-by-category rows).
    Either way, no separate cron/cleanup job is needed — visibility is
    computed at read time from the current date.

    display_order controls where among the OTHER permanent/curated
    rows (not counting Recommended for You / Continue Watching /
    Popular Languages / Studios, which are fixed) this one sits —
    ascending, so 1 shows before 2. Date-windowed specials ignore this
    and always render first, same as before.

    Delete removes it and its video links entirely; is_disabled is the
    softer "hide without deleting" toggle, same End-vs-Delete
    distinction used for live streams.
    """
    __tablename__ = "special_categories"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title = Column(String(200), nullable=False)
    visible_from = Column(Date, nullable=True)
    visible_to = Column(Date, nullable=True)
    display_order = Column(Integer, nullable=False, default=0)
    section = Column(Enum(VideoSection), nullable=False, default=VideoSection.play)
    is_disabled = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class SpecialCategoryVideo(Base):
    """One row per video included in a SpecialCategory — a simple
    many-to-many join, since one video could plausibly appear in more
    than one special row and a special row holds many videos.
    """
    __tablename__ = "special_category_videos"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    special_category_id = Column(UUID(as_uuid=True), ForeignKey("special_categories.id"), nullable=False, index=True)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=False, index=True)
    added_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class LiveStream(Base):
    """A live event, backed by Mux (Bunny Stream has no live-streaming
    support — see routers/mux_services.py). mux_stream_key is the RTMP
    broadcast secret — shown to the creator/admin who owns this stream
    ONLY, never in any public-facing response. Anyone with this key
    could push a fake broadcast under this stream's identity, same
    sensitivity as a password.

    status starts "idle" right after creation via the Mux API, flips to
    "active" the moment Mux's video.live_stream.active webhook fires
    (real broadcast started), and "ended" either when the encoder
    disconnects (video.live_stream.idle webhook) or the owner/admin
    manually ends it. Mux auto-records every session to a VOD asset,
    but wiring that recording into theomy's own Video catalog is a
    later step, not part of this pass.

    Viewer access IS gated — see routers/live_streams.py's
    _check_live_access, which mirrors videos.py's _check_video_access:
    a subscription covering this event's section, or a paid
    LiveStreamPurchase row when monetization_type is pay_per_stream.

    promo_from / scheduled_start_at drive the "announce it before it
    airs" flow: the event is listed publicly from promo_from onwards
    showing its scheduled_start_at, but stays unplayable until status
    actually flips to "active" (i.e. the encoder really connected) —
    deliberately NOT at the scheduled time, so a show that starts late
    never leaves viewers staring at an empty player. Both are optional;
    leaving them null keeps the old behaviour (visible only once live).

    is_disabled is the soft "hide without destroying the Mux resource"
    toggle, the same End-vs-Delete distinction SpecialCategory uses.
    """
    __tablename__ = "live_streams"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    section = Column(Enum(VideoSection), nullable=False, default=VideoSection.play)
    poster_image_url = Column(String(500), nullable=True)

    uploaded_by_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    uploaded_by_admin_id = Column(UUID(as_uuid=True), ForeignKey("admin_users.id"), nullable=True)

    status = Column(Enum(LiveStreamStatus), nullable=False, default=LiveStreamStatus.idle)

    mux_live_stream_id = Column(String(255), nullable=False)
    mux_playback_id = Column(String(255), nullable=False)
    mux_stream_key = Column(String(255), nullable=False)

    # Scheduling / promotion. scheduled_start_at is the advertised show
    # time (displayed to viewers); promo_from is the date the event
    # starts appearing publicly. Null promo_from = don't pre-announce.
    scheduled_start_at = Column(DateTime(timezone=True), nullable=True)
    promo_from = Column(Date, nullable=True)

    # Monetization. price_* are only meaningful for pay_per_stream, and
    # both currencies are set explicitly by the organiser rather than
    # auto-converted — same reasoning as VideoPricing.
    monetization_type = Column(
        Enum(LiveStreamMonetization), nullable=False,
        default=LiveStreamMonetization.subscription,
    )
    price_inr = Column(Numeric(10, 2), nullable=True)
    price_usd = Column(Numeric(10, 2), nullable=True)

    is_disabled = Column(Boolean, nullable=False, default=False)

    started_at = Column(DateTime(timezone=True), nullable=True)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class LiveStreamPurchase(Base):
    """One row per Pay-Per-Streaming ticket. Deliberately mirrors
    VideoPurchase (same Razorpay order->verify lifecycle, same
    created/paid/failed statuses) rather than inventing a second
    payment shape — see routers/video_payments.py for the flow this
    copies.

    Access granted here is permanent for this event, matching
    VideoPurchase's buy-once-watch-forever rule: there's no expires_at,
    so if the broadcast's recording is later published under the same
    event, the ticket holder keeps access to it.
    """
    __tablename__ = "live_stream_purchases"
    __table_args__ = (
        UniqueConstraint("user_id", "live_stream_id", name="uq_user_live_stream_purchase"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    live_stream_id = Column(UUID(as_uuid=True), ForeignKey("live_streams.id"), nullable=False, index=True)

    gateway = Column(Enum(PaymentGateway), nullable=False, default=PaymentGateway.razorpay)
    gateway_order_id = Column(String(255), nullable=True)
    gateway_payment_id = Column(String(255), nullable=True)

    amount = Column(Numeric(10, 2), nullable=False)
    currency = Column(String(3), nullable=False, default="INR")
    status = Column(Enum(PaymentStatus), nullable=False, default=PaymentStatus.created)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class Ad(Base):
    """A reusable ad definition — just a name and a VAST tag URL (from
    Google Ad Manager, or any VAST-compliant ad network). theomy doesn't
    host ad creatives itself; the VAST tag is what the player's Google
    IMA SDK integration actually requests at playback time to get the
    real ad creative, tracking pixels, and skip-button rules. One Ad
    can be reused as a cue point across many videos.
    """
    __tablename__ = "ads"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(200), nullable=False)
    vast_tag_url = Column(String(2000), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class AdCuePoint(Base):
    """Where a given Ad plays within a specific video. offset_seconds=0
    is a pre-roll (plays before the content starts); any positive value
    is a mid-roll at that point in the video. Only ever takes effect
    when the video's own has_ads is True — toggling has_ads off hides
    every cue point for that video without deleting them, so re-
    enabling ads later doesn't require re-entering the schedule.
    """
    __tablename__ = "ad_cue_points"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=False, index=True)
    ad_id = Column(UUID(as_uuid=True), ForeignKey("ads.id"), nullable=False)
    offset_seconds = Column(Integer, nullable=False, default=0)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class VideoLike(Base):
    """One row per (user, video) — existence means that user likes that
    video. Same toggle-by-row-existence pattern as PostLike above. Real
    videos only (unlike MyListItem) — the thumbs-up on demo cards stays
    decorative since there's no real Video row to attach a like to.
    """
    __tablename__ = "video_likes"
    __table_args__ = (UniqueConstraint("user_id", "video_id", name="uq_user_video_like"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=False, index=True)
    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class VideoPurchase(Base):
    """Phase 4 — one row per successful Pay-Per-Video purchase. A user
    only gets playback access to a pay_per_video Video once a row exists
    here with status='paid' for that (user, video) pair. Deliberately
    mirrors Payment's created->paid/failed lifecycle and Razorpay
    signature-verification pattern (see routers/payments.py) rather than
    inventing a new one.

    Access granted here is permanent (buy-once-watch-forever), matching
    how the Video model's docstring frames Pay-Per-Video as a purchase,
    not a timed rental — there's no expires_at by design. Only INR/
    Razorpay is wired up in this pass, same India-only scope as the
    donation flow; USD/Stripe pay-per-video checkout is not built yet
    even though VideoPricing already stores a price_usd for display.
    """
    __tablename__ = "video_purchases"
    __table_args__ = (UniqueConstraint("user_id", "video_id", name="uq_user_video_purchase"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=False, index=True)

    gateway = Column(Enum(PaymentGateway), nullable=False, default=PaymentGateway.razorpay)
    gateway_order_id = Column(String(255), nullable=True)
    gateway_payment_id = Column(String(255), nullable=True)

    amount = Column(Numeric(10, 2), nullable=False)
    currency = Column(String(3), nullable=False, default="INR")
    status = Column(Enum(PaymentStatus), nullable=False, default=PaymentStatus.created)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class PageHeroContentType(str, enum.Enum):
    image = "image"
    video = "video"
    text = "text"


class PageHero(Base):
    """Admin-editable hero banner shown at the top of Plays, Archive,
    Community, and Ticketing — replaces what used to be hardcoded
    image/video files bundled straight into the frontend build (e.g.
    src/assets/HeroVideo/, src/Archive/assets/ArchiveVideo/), which
    required a developer to drop in a file and rebuild. One row per
    page_key ("plays" | "archive" | "community" | "ticketing").
    content_type picks what's shown as the background: uploaded
    image(s), uploaded video(s) — see PageHeroMedia, which holds the
    (possibly several) media files for a slideshow/rotation, matching
    the old multi-file HeroVideo folder / multi-poster fallback
    behavior — or no media at all (a plain-color background with just
    the text). `media_url` is legacy from before multi-media support
    and is no longer written to; PageHeroMedia is the source of truth.
    """
    __tablename__ = "page_heroes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    page_key = Column(String(20), unique=True, nullable=False, index=True)
    content_type = Column(Enum(PageHeroContentType), nullable=False, default=PageHeroContentType.text)
    media_url = Column(String(500), nullable=True)  # legacy, unused — see PageHeroMedia

    eyebrow = Column(String(100), nullable=True)
    headline = Column(String(255), nullable=False)
    subtext = Column(Text, nullable=True)

    updated_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    media = relationship("PageHeroMedia", order_by="PageHeroMedia.display_order", cascade="all, delete-orphan")


class PageHeroMedia(Base):
    """One image or video file belonging to a PageHero — a hero can hold
    several (a slideshow of images, or several videos played one after
    another), matching the old file-drop behavior where multiple files
    in src/assets/HeroVideo/ all played in sequence, or multiple poster
    images cross-faded. All items under one PageHero share that hero's
    content_type (never mixed image+video within one page's hero).
    display_order controls playback/slideshow order — lowest first.

    eyebrow/headline/subtext are OPTIONAL per-item overrides — when set,
    this item shows its own text while it's playing/displayed (matching
    ArchiveHeroSlide/TheaterHeroSlide's per-slide text); when left null,
    the item falls back to the parent PageHero's shared eyebrow/
    headline/subtext, so an existing single-text-for-all-media hero
    keeps working unchanged.
    """
    __tablename__ = "page_hero_media"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    page_hero_id = Column(UUID(as_uuid=True), ForeignKey("page_heroes.id", ondelete="CASCADE"), nullable=False, index=True)
    media_url = Column(String(500), nullable=False)
    display_order = Column(Integer, nullable=False, default=0)

    eyebrow = Column(String(100), nullable=True)
    headline = Column(String(255), nullable=True)
    subtext = Column(Text, nullable=True)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class TheaterHeroSlide(Base):
    """Replaces the old hardcoded SHOWS array (src/Theater/showsData.js)
    that powered TheaterHero.jsx — the auto-advancing full-bleed
    carousel at the top of Ticketing, with its bottom row of small
    circular thumbnails to jump between slides. Was previously 8
    baked-in demo shows with a "large" and "small" copy of the same
    photo per show (src/Theater/assets/portraits/{large,small}/); now
    fully admin-managed (Admin > Ticketing Hero Slides). One uploaded
    image serves both the large background AND the small circular
    thumbnail — resized by CSS, no need for two separate files.
    """
    __tablename__ = "theater_hero_slides"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    image_url = Column(String(500), nullable=False)
    category = Column(String(100), nullable=True)
    venue = Column(String(255), nullable=True)
    title = Column(String(255), nullable=False)
    synopsis = Column(Text, nullable=True)
    display_order = Column(Integer, nullable=False, default=0)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class ArchiveHeroSlide(Base):
    """The Archive page's hero — same auto-advancing slideshow-with-
    thumbnail-picker pattern as TheaterHeroSlide, but each Archive
    slide gets its own eyebrow/headline/subtext text (Theater's
    category/venue/title/synopsis don't map cleanly to Archive, which
    has no venue). Fully admin-managed (Admin > Archive Hero Slides) —
    replaces the older single-shared-text PageHero record for
    page_key="archive", now that each slide needs its own caption.
    """
    __tablename__ = "archive_hero_slides"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    image_url = Column(String(500), nullable=False)
    eyebrow = Column(String(100), nullable=True)
    headline = Column(String(255), nullable=False)
    subtext = Column(Text, nullable=True)
    display_order = Column(Integer, nullable=False, default=0)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class SitePage(Base):
    """Static content pages (About Us, Contact Us, and the "applicable
    policies" — Privacy, Terms, Cookie Policy) — admin-editable from
    Admin > Content & Policy Management instead of being hardcoded
    text in the frontend. slug is the fixed identifier used to fetch a
    given page ("about" | "contact" | "privacy" | "terms" | "cookies").
    """
    __tablename__ = "site_pages"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug = Column(String(30), unique=True, nullable=False, index=True)
    title = Column(String(255), nullable=False)
    content = Column(Text, nullable=False, default="")

    updated_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class FaqItem(Base):
    """One question/answer pair on the FAQs page — admin-managed
    (Admin > Content & Policy Management), add/edit/delete/reorder any
    time.
    """
    __tablename__ = "faq_items"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    question = Column(String(500), nullable=False)
    answer = Column(Text, nullable=False)
    display_order = Column(Integer, nullable=False, default=0)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class AdBanner(Base):
    """Promotional image banner shown at the very top of a page, right
    below the nav and above that page's own hero — auto-slides through
    every currently-active banner assigned to that page (see
    AdBannerPage). Fully admin-managed (Admin > Ad Banners): upload an
    image, set where it opens (redirect_url, always in a new tab),
    which page(s) it should appear on, and a start/end date window.
    Only shown while is_active is on AND today falls within
    [start_date, end_date] inclusive — both checked server-side in the
    public endpoint, not left to the frontend to filter. is_active is
    a manual override for "pause this without deleting or fiddling
    with dates" — a banner can be within its date window and still be
    switched off.
    """
    __tablename__ = "ad_banners"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    image_url = Column(String(500), nullable=False)
    redirect_url = Column(String(2000), nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    display_order = Column(Integer, nullable=False, default=0)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    pages = relationship("AdBannerPage", cascade="all, delete-orphan")


class AdBannerPage(Base):
    """One page this AdBanner should appear on — page_key is one of
    "plays" | "archive" | "mylist" | "community" | "ticketing". A
    banner assigned to all 5 is just 5 rows here; there's no separate
    "ALL" sentinel value — Admin's "select all" checkbox is purely a
    UI convenience that ticks every individual page checkbox.
    """
    __tablename__ = "ad_banner_pages"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ad_banner_id = Column(UUID(as_uuid=True), ForeignKey("ad_banners.id", ondelete="CASCADE"), nullable=False, index=True)
    page_key = Column(String(20), nullable=False, index=True)


class OrganiserProfileSection(Base):
    """One named, rich-text section of a Plays Organiser's "About"
    page — e.g. "About", "Early days", "Selected plays", "Awards", or
    any custom title the organiser/admin chooses. content_html is
    produced by a simple contentEditable rich-text editor on the
    frontend (bold/underline/color/font size), stored as sanitized-on-
    render HTML — NOT arbitrary user HTML trusted blindly elsewhere.
    Editable by the organiser themselves (Manage Profile > About) and
    by an admin (User Management > that organiser's About Page).
    """
    __tablename__ = "organiser_profile_sections"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    content_html = Column(Text, nullable=False, default="")
    display_order = Column(Integer, nullable=False, default=0)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class DiscoveryRowSetting(Base):
    """Whole-row on/off switch for the "Popular Languages" / "Studios"
    discovery rows on Plays/Archive — row_key is "languages" |
    "studios". Missing a row for a given key means "visible" (the
    default) — a row only exists here once an admin has actually
    touched its visibility.
    """
    __tablename__ = "discovery_row_settings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    row_key = Column(String(20), unique=True, nullable=False)
    is_visible = Column(Boolean, nullable=False, default=True)


class DiscoveryHiddenItem(Base):
    """One specific hidden tile within a discovery row — e.g. hide just
    "Bengali" from Popular Languages, or just one organiser from
    Studios, without turning off the whole row. item_key is the
    language name for row_key="languages", or the organiser's User.id
    (as a string) for row_key="studios".
    """
    __tablename__ = "discovery_hidden_items"
    __table_args__ = (UniqueConstraint("row_key", "item_key", name="uq_discovery_hidden_item"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    row_key = Column(String(20), nullable=False, index=True)
    item_key = Column(String(255), nullable=False)


# ============================================================================
# UPI Autopay, second generation — variable-amount mandates
#
# Added January 2027. Nothing above this line changed:
# Base.metadata.create_all creates these tables on the next startup and
# leaves every existing table exactly as it is.
#
# Why a new set of tables rather than columns on autopay_subscriptions:
# that table is built around Razorpay SUBSCRIPTIONS, where Razorpay owns
# the plan, the amount and the schedule. These tables are built around
# Razorpay RECURRING PAYMENTS, where the customer approves a ceiling once
# and WE decide what to charge and when. The two models do not overlap
# enough to share a table, and create_all could not add the columns
# anyway. autopay_subscriptions stays as the record of the old flow.
# ============================================================================


class UpiMandate(Base):
    """One customer's standing permission to be debited — the thing the
    customer approves in their UPI app, once.

    `max_amount` is the ceiling they approved and is shown to them at that
    moment. It can never be exceeded: a debit above it is rejected by the
    bank, not by us. It is also fixed for the life of the mandate, so the
    headroom chosen at signup (autopay_config.mandate_multiple) is a
    permanent decision for that customer.

    `razorpay_token_id` is what every later debit is raised against. Losing
    it means losing the ability to charge that customer at all, so it is
    written in the same transaction that confirms the authorisation.

    status: "created" (order made, customer has not approved yet) |
    "active" (approved, debitable) | "cancelled" (by us or by the customer
    from their UPI app) | "expired" (past expire_at) | "rejected".
    """
    __tablename__ = "upi_mandates"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)

    razorpay_customer_id = Column(String(100), nullable=True)
    # Null until the customer approves. Unique so the same token can never
    # be recorded twice by a racing webhook and verify call.
    razorpay_token_id = Column(String(100), nullable=True, unique=True, index=True)
    razorpay_auth_order_id = Column(String(100), nullable=False, index=True)
    razorpay_auth_payment_id = Column(String(100), nullable=True)

    # The approved ceiling, in rupees. Stored as money rather than paise to
    # match every other amount in this file; the Razorpay call converts.
    max_amount = Column(Numeric(10, 2), nullable=False)

    # What was sent to Razorpay as the token frequency ("monthly",
    # "yearly", ...). Kept verbatim because it cannot be changed later and
    # it decides how often a debit is allowed.
    frequency = Column(String(20), nullable=False, default="monthly")
    # The same cadence in our own terms (1, 6, 12), so the scheduler never
    # has to map Razorpay's vocabulary back to months.
    cycle_months = Column(Integer, nullable=False, default=1)

    status = Column(String(20), nullable=False, default="created")

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    registered_at = Column(DateTime(timezone=True), nullable=True)
    expire_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)


class RecurringSubscription(Base):
    """What a customer is currently signed up for, and when the next debit
    is due. One row per live auto-renew.

    Separate from upi_mandates because the two have different lifetimes: a
    customer who switches from Contemporary to Heritage keeps the same
    mandate (the new price is inside the ceiling they already approved) but
    gets a new billing cycle. Separate from `subscriptions` because that
    table is about ACCESS — what the player checks — and is written by the
    one-time flow too.

    `next_charge_at` is the single source of truth for the schedule. It is
    stored in UTC like every other timestamp here, but it is always
    COMPUTED in IST: the customer, the bank and the GST invoice all work on
    Indian calendar days, and the server may not be in India.

    `use_reward_points` is the customer's standing choice at checkout. With
    it on, every charge is reduced by whatever points are left in their
    balance (never below autopay_config.min_charge_amount) until they run
    out; then full price resumes. They can turn it off from Manage Profile.

    status: "active" | "cancelled" (no further debits; access runs to the
    end of the period already paid for) | "halted" (too many failed
    debits — needs the customer to act).
    """
    __tablename__ = "recurring_subscriptions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    mandate_id = Column(UUID(as_uuid=True), ForeignKey("upi_mandates.id"), nullable=False, index=True)
    # The ONE subscriptions row every renewal extends. Null until the first
    # charge succeeds, exactly as autopay_subscriptions.subscription_id was.
    subscription_id = Column(UUID(as_uuid=True), ForeignKey("subscriptions.id"), nullable=True)

    # plan_id for finding everyone affected by a price change; plan_name
    # kept alongside it because that is what subscriptions, payments and
    # the access checks all speak.
    plan_id = Column(UUID(as_uuid=True), ForeignKey("subscription_plans.id"), nullable=True, index=True)
    plan_name = Column(String(50), nullable=False)
    duration_label = Column(String(50), nullable=False)
    screens = Column(Integer, nullable=False, default=1)

    next_charge_at = Column(DateTime(timezone=True), nullable=True, index=True)
    use_reward_points = Column(Boolean, nullable=False, default=False)

    status = Column(String(20), nullable=False, default="active", index=True)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    cancelled_at = Column(DateTime(timezone=True), nullable=True)


class AutopayCharge(Base):
    """One attempt to take money for one billing cycle.

    This is the table that makes the scheduler safe to run every few
    minutes. The unique constraint on (recurring_subscription_id,
    scheduled_for) is the real guard: two workers that both decide a charge
    is due will both try to insert, and the second one fails instead of
    debiting the customer twice. The same trick as
    autopay_renewal_reminders, for much higher stakes.

    The amounts are written when the row is created, BEFORE the debit is
    raised, because the customer is told the exact figure 24 hours ahead
    and that figure must not move afterwards. A price change that lands in
    between therefore applies from the NEXT cycle, not this one.

    status: "scheduled" (row claimed, nothing sent yet) | "notified"
    (pre-debit notice out) | "submitted" (debit raised with Razorpay) |
    "captured" (money received) | "failed" | "skipped" (nothing to take,
    e.g. the subscription was cancelled before the due date).
    """
    __tablename__ = "autopay_charges"
    __table_args__ = (
        UniqueConstraint("recurring_subscription_id", "scheduled_for",
                         name="uq_autopay_charge_per_cycle"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    recurring_subscription_id = Column(
        UUID(as_uuid=True), ForeignKey("recurring_subscriptions.id"), nullable=False, index=True
    )
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)

    # The cycle this charge is for — part of the key above, so the next
    # cycle is always a different row.
    scheduled_for = Column(DateTime(timezone=True), nullable=False, index=True)

    base_amount = Column(Numeric(10, 2), nullable=False)
    reward_points_used = Column(Integer, nullable=False, default=0)
    tax_amount = Column(Numeric(10, 2), nullable=False, default=0)
    total_amount = Column(Numeric(10, 2), nullable=False)

    razorpay_order_id = Column(String(100), nullable=True)
    razorpay_payment_id = Column(String(100), nullable=True, index=True)
    # Written once the money is in, so invoices and the customer's payment
    # history keep coming from the one table they always came from.
    payment_id = Column(UUID(as_uuid=True), ForeignKey("payments.id"), nullable=True)

    status = Column(String(20), nullable=False, default="scheduled", index=True)
    attempt_no = Column(Integer, nullable=False, default=0)
    last_error = Column(Text, nullable=True)

    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    notified_at = Column(DateTime(timezone=True), nullable=True)
    charged_at = Column(DateTime(timezone=True), nullable=True)


class AutopayConfig(Base):
    """Single-row table holding the knobs for auto-renew, the same pattern
    as tax_config: the admin edits the one row and the next charge picks it
    up with no redeploy.

    mandate_multiple is the only one that is permanent once used — it sets
    the ceiling a customer approves, and that customer's ceiling never
    changes afterwards. Editing it here only affects people who subscribe
    from that moment on.
    """
    __tablename__ = "autopay_config"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # Ceiling = what the customer is buying x this. 2.5 on a Rs 99 plan
    # shows the customer "up to Rs 250" in their UPI app and leaves room
    # for future price rises without a fresh approval.
    mandate_multiple = Column(Numeric(4, 2), nullable=False, default=Decimal("2.5"))
    # Days of slack added to access so a charge that lands late, or is
    # retried, never locks a paying customer out. Same meaning as
    # AUTOPAY_GRACE_DAYS was in autopay.py.
    grace_days = Column(Integer, nullable=False, default=3)
    # How many days ahead our own "your renewal is coming" message goes.
    reminder_days = Column(Integer, nullable=False, default=3)
    # A debit is never raised for less than this. Reward points can bring a
    # charge down to it but not below: a zero-rupee debit is not possible,
    # and a cycle with no debit at all leaves the mandate unexercised.
    min_charge_amount = Column(Numeric(10, 2), nullable=False, default=Decimal("1"))
    # The pre-debit notice is mandatory 24 hours ahead, so the scheduler
    # must start a cycle earlier than that. A couple of hours of margin
    # covers a slow queue or a restart.
    notify_hours_before = Column(Integer, nullable=False, default=26)
    # How many times a failed debit is retried before the subscription is
    # marked halted.
    max_charge_attempts = Column(Integer, nullable=False, default=3)

    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class PlanPriceChange(Base):
    """One row every time an admin changes a plan's price.

    Exists for two reasons. First, the customer has to be told, and a
    record of who was told about which change is what answers "I was never
    informed" months later. Second, a price is money: knowing who changed
    it, when, and how many people it hit is worth keeping even when nobody
    asks.

    The new price takes effect on each subscriber's NEXT charge — the
    current cycle is already paid for and is never touched.
    """
    __tablename__ = "plan_price_changes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plan_id = Column(UUID(as_uuid=True), ForeignKey("subscription_plans.id"), nullable=False, index=True)
    plan_name = Column(String(50), nullable=False)
    admin_id = Column(UUID(as_uuid=True), nullable=True)

    old_base_price = Column(Numeric(10, 2), nullable=False)
    new_base_price = Column(Numeric(10, 2), nullable=False)
    old_per_extra_screen = Column(Numeric(10, 2), nullable=False, default=0)
    new_per_extra_screen = Column(Numeric(10, 2), nullable=False, default=0)

    # Counted at the moment of the change and frozen, so the admin screen
    # shows what was true then rather than recounting later.
    affected_subscriber_count = Column(Integer, nullable=False, default=0)

    changed_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    emails_started_at = Column(DateTime(timezone=True), nullable=True)


class PriceChangeNotice(Base):
    """One row per "we told this person about this price change".

    Its only job is to stop the same person being emailed twice when the
    sender runs again — the same guard, for the same reason, as
    autopay_renewal_reminders.
    """
    __tablename__ = "price_change_notices"
    __table_args__ = (
        UniqueConstraint("price_change_id", "user_id", name="uq_price_change_notice_per_user"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    price_change_id = Column(
        UUID(as_uuid=True), ForeignKey("plan_price_changes.id"), nullable=False, index=True
    )
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    sent_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
