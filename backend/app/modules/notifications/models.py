# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Notification ORM models.

Tables:
    oe_notifications_notification - per-user in-app notifications
    oe_notification_preference     - per-user, per-event-type channel routing
    oe_notification_digest_queue   - queued payloads for hourly/daily digest
    oe_notification_webhook_target - admin-managed webhook endpoints (Epic B)
    oe_notification_digest_setting - per-user grouped digest: channels, schedule, quiet hours
    oe_notification_project_digest - per-project digest posted to the project's team chat
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base


class Notification(Base):
    """In-app notification for a single user.

    Notifications use i18n keys (``title_key``, ``body_key``) so the frontend
    can render them in the user's locale.  ``body_context`` carries interpolation
    variables for the translation template.
    """

    __tablename__ = "oe_notifications_notification"
    __table_args__ = (
        Index("ix_notification_user_read", "user_id", "is_read"),
        Index("ix_notification_user_created", "user_id", "created_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_users_user.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    notification_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        index=True,
    )
    entity_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    entity_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    title_key: Mapped[str] = mapped_column(String(255), nullable=False)
    body_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    body_context: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )
    action_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0", index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        "metadata",
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )

    def __repr__(self) -> str:
        status = "read" if self.is_read else "unread"
        return f"<Notification {self.notification_type} [{status}] for user={self.user_id}>"


class NotificationPreference(Base):
    """Per-user, per-event-type, per-channel notification routing.

    Looked up by :func:`NotificationService.enqueue_or_dispatch` to decide
    whether to dispatch an event to the in-app sink immediately, route it
    through email/webhook, or queue it for the hourly/daily digest.
    """

    __tablename__ = "oe_notification_preference"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "event_type",
            "channel",
            name="uq_oe_notification_preference_user_event_channel",
        ),
        Index("ix_oe_notification_preference_user_id", "user_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_users_user.id", ondelete="CASCADE"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="1",
    )
    digest: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="realtime",
        server_default="realtime",
    )

    def __repr__(self) -> str:
        return (
            f"<NotificationPreference user={self.user_id} "
            f"event={self.event_type} channel={self.channel} "
            f"enabled={self.enabled} digest={self.digest}>"
        )


class NotificationDigestQueue(Base):
    """Queued notification payload waiting for the next digest flush.

    ``scheduled_for`` is set when the row is created - ``now() + interval``
    where the interval depends on the user's chosen digest cadence
    (``hourly`` → +1h, ``daily`` → next 09:00 local UTC).  The flusher
    picks up every row with ``scheduled_for <= now AND sent_at IS NULL``,
    groups by ``(user_id, channel)``, sends one combined notification per
    group, and marks the rows as sent.
    """

    __tablename__ = "oe_notification_digest_queue"
    __table_args__ = (
        Index(
            "ix_oe_notification_digest_queue_scheduled_for_sent_at",
            "scheduled_for",
            "sent_at",
        ),
        Index("ix_oe_notification_digest_queue_user_id", "user_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_users_user.id", ondelete="CASCADE"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )
    scheduled_for: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # Set on grouped-digest rows (channel ``digest`` for a person, ``project``
    # for a project's team chat) so the flush can group per project.
    project_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    category: Mapped[str | None] = mapped_column(String(32), nullable=True)

    def __repr__(self) -> str:
        sent = "sent" if self.sent_at else "pending"
        return f"<NotificationDigestQueue user={self.user_id} event={self.event_type} channel={self.channel} [{sent}]>"


class WebhookTarget(Base):
    """Admin-managed webhook endpoint that consumes ``notifications.dispatch.webhook``.

    Each row is one outbound POST destination.  When the notification
    dispatcher fires a ``webhook`` channel, every active target whose
    ``event_filter`` matches the event type receives the payload as
    JSON.  ``secret`` is optional; when set it is included as a
    HMAC-SHA256 signature in the ``X-OE-Signature`` header so
    downstream services can verify authenticity.

    Idempotency: the dispatcher uses a per-event UUID4 idempotency key
    that downstream consumers can dedupe on.  ``failure_count`` /
    ``last_status`` track the most recent delivery so the Admin UI can
    surface broken endpoints without trawling logs.

    NOT scoped to ``user_id`` - webhooks are tenant-global plumbing,
    not per-user channels.  RBAC at the router edge restricts CRUD to
    admins.
    """

    __tablename__ = "oe_notification_webhook_target"
    __table_args__ = (Index("ix_oe_notification_webhook_target_active", "active"),)

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    # Comma-separated list of event-type patterns this target should
    # receive.  ``*`` is wildcard.  Stored as a string (not JSON array)
    # so SQLite indexes can lean on it for substring searches when the
    # list grows.
    event_filter: Mapped[str] = mapped_column(
        String(1024),
        nullable=False,
        default="*",
        server_default="*",
    )
    secret: Mapped[str | None] = mapped_column(String(255), nullable=True)
    active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="1",
    )
    last_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    failure_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    def __repr__(self) -> str:
        return f"<WebhookTarget {self.name!r} url={self.url[:40]}... active={self.active}>"


class NotificationDigestSetting(Base):
    """One person's grouped digest: where it goes, when, and in what language.

    ``channels`` lists delivery channels (``email``, ``inapp``, ``telegram``,
    ``slack``, ``teams``, ``discord``, ``whatsapp``); a messenger channel
    posts through the person's own active connector on the Integrations page.
    Quiet hours are local hours: a digest that falls due inside the window
    waits and goes out when it ends. ``timezone`` / ``locale`` fall back to
    the user's profile when empty.
    """

    __tablename__ = "oe_notification_digest_setting"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_users_user.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    frequency: Mapped[str] = mapped_column(String(16), nullable=False, default="daily", server_default="daily")
    channels: Mapped[list] = mapped_column(  # type: ignore[assignment]
        JSON, nullable=False, default=list, server_default="[]"
    )
    send_hour: Mapped[int] = mapped_column(Integer, nullable=False, default=8, server_default="8")
    quiet_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quiet_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    timezone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    locale: Mapped[str | None] = mapped_column(String(10), nullable=True)
    ai_summary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    # Projects whose published documents the person follows besides the ones
    # they own or hold items in.
    project_ids: Mapped[list] = mapped_column(  # type: ignore[assignment]
        JSON, nullable=False, default=list, server_default="[]"
    )
    unsubscribe_token: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<NotificationDigestSetting user={self.user_id} enabled={self.enabled} {self.frequency}>"


class ProjectDigestSetting(Base):
    """A project's digest, posted to its team chat connectors.

    ``integration_ids`` are ``IntegrationConfig`` rows scoped to the project
    (a Slack/Teams/Telegram/... room the whole team reads).
    """

    __tablename__ = "oe_notification_project_digest"

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    frequency: Mapped[str] = mapped_column(String(16), nullable=False, default="daily", server_default="daily")
    send_hour: Mapped[int] = mapped_column(Integer, nullable=False, default=8, server_default="8")
    timezone: Mapped[str] = mapped_column(String(50), nullable=False, default="UTC", server_default="UTC")
    locale: Mapped[str] = mapped_column(String(10), nullable=False, default="en", server_default="en")
    quiet_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quiet_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ai_summary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    integration_ids: Mapped[list] = mapped_column(  # type: ignore[assignment]
        JSON, nullable=False, default=list, server_default="[]"
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<ProjectDigestSetting project={self.project_id} enabled={self.enabled}>"
