"""Grouped event digest: schedule, rendering, queue, per-channel flush, AI fallback.

Messenger and mail senders are replaced, so no network is touched. The
database tests run on a transaction-isolated PostgreSQL session.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.modules.ai_agents.llm import ScriptedLLM
from app.modules.ai_agents.models import ProjectAgentGuard
from app.modules.integrations.models import IntegrationConfig
from app.modules.notifications import digest_ai, digest_senders
from app.modules.notifications.digest_content import DigestItem, group_items, render_digest
from app.modules.notifications.digest_schedule import in_quiet_hours, is_due
from app.modules.notifications.digest_service import DigestService
from app.modules.notifications.models import Notification, NotificationDigestQueue
from app.modules.notifications.service import NotificationService
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

TODAY = date(2026, 12, 1)
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


# ── Schedule (pure) ─────────────────────────────────────────────────────────


def test_quiet_hours_plain_and_wrapping_window():
    assert in_quiet_hours(13, 12, 14)
    assert not in_quiet_hours(14, 12, 14)
    assert in_quiet_hours(23, 22, 7)
    assert in_quiet_hours(3, 22, 7)
    assert not in_quiet_hours(12, 22, 7)
    assert not in_quiet_hours(5, None, None)
    assert not in_quiet_hours(5, 8, 8)


def _due(now, **kw):
    base = {
        "last_sent_at": None,
        "frequency": "daily",
        "send_hour": 8,
        "tz_name": "UTC",
        "quiet_start": None,
        "quiet_end": None,
    }
    return is_due(now=now, **{**base, **kw})


def test_daily_waits_for_the_send_hour_in_the_users_timezone():
    # 06:00 UTC is 07:00 in Berlin (winter): before the 08:00 send hour.
    now = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)
    assert not _due(now, tz_name="Europe/Berlin")
    assert _due(now + timedelta(hours=1), tz_name="Europe/Berlin")
    # Already sent today (local date): not due again.
    assert not _due(now + timedelta(hours=2), tz_name="Europe/Berlin", last_sent_at=now + timedelta(hours=1))
    # Sent yesterday: due.
    assert _due(now + timedelta(hours=2), tz_name="Europe/Berlin", last_sent_at=now - timedelta(days=1))


def test_hourly_needs_an_hour_since_the_last_one():
    assert _due(NOW, frequency="hourly", last_sent_at=NOW - timedelta(minutes=30)) is False
    assert _due(NOW, frequency="hourly", last_sent_at=NOW - timedelta(minutes=61)) is True


def test_quiet_hours_hold_a_due_digest_until_they_end():
    night = datetime(2026, 12, 1, 23, 0, tzinfo=UTC)
    kw = {"quiet_start": 22, "quiet_end": 7, "last_sent_at": night - timedelta(days=1), "send_hour": 6}
    assert not _due(night, **kw)
    assert not _due(datetime(2026, 12, 2, 5, 0, tzinfo=UTC), **kw)
    assert _due(datetime(2026, 12, 2, 7, 0, tzinfo=UTC), **kw)


def test_send_hour_inside_quiet_window_is_sent_when_it_ends():
    kw = {"quiet_start": 22, "quiet_end": 7, "send_hour": 23}
    last = datetime(2026, 11, 30, 23, 5, tzinfo=UTC)
    assert not _due(datetime(2026, 12, 1, 23, 0, tzinfo=UTC), last_sent_at=last, **kw)
    assert _due(datetime(2026, 12, 2, 7, 0, tzinfo=UTC), last_sent_at=last, **kw)
    assert not _due(datetime(2026, 12, 2, 8, 0, tzinfo=UTC), last_sent_at=datetime(2026, 12, 2, 7, 1, tzinfo=UTC), **kw)


# ── Rendering (pure) ────────────────────────────────────────────────────────


def _items():
    return [
        DigestItem(
            category="approval_waiting",
            title="Pay app 4",
            project_id="p1",
            project_name="Tower",
            entity_type="approval",
            entity_id="a1",
            since=datetime(2026, 11, 27, tzinfo=UTC),
            url="/governance",
        ),
        DigestItem(
            category="issue_overdue",
            title="Fix leak",
            ref="RFI-7",
            project_id="p1",
            project_name="Tower",
            entity_type="rfi",
            entity_id="r1",
            due=date(2026, 11, 28),
        ),
        DigestItem(
            category="document_published",
            title="A-101 P02",
            project_id="p2",
            project_name="Bridge",
            entity_type="cde_revision",
            entity_id="d1",
        ),
        DigestItem(
            category="ncr_due",
            title="Honeycombing",
            project_id="p1",
            project_name="Tower",
            entity_type="ncr",
            entity_id="n1",
            due=date(2026, 12, 3),
        ),
    ]


def test_grouping_is_per_project_then_category_order():
    groups = group_items(_items())
    assert [name for _pid, name, _g in groups] == ["Bridge", "Tower"]
    tower = {c: rows for c, rows in groups[1][2]}
    assert list(tower) == ["approval_waiting", "issue_overdue", "ncr_due"]


def test_deterministic_text_has_delay_days_and_overdue_days():
    out = render_digest(_items(), locale="en", today=TODAY, base_url="https://erp.example")
    assert "Tower" in out.text and "Bridge" in out.text
    assert "waiting 4 d" in out.text
    assert "3 d overdue" in out.text
    assert "https://erp.example/governance" in out.text
    assert out.count == 4
    assert out.ai_summary is None
    assert "AI summary" not in out.text


def test_digest_is_rendered_in_the_users_language_with_english_fallback():
    de = render_digest(_items(), locale="de", today=TODAY)
    assert "Freigaben, die auf Sie warten" in de.text
    assert "3 T überfällig" in de.text
    pl = render_digest(_items(), locale="xx", today=TODAY)  # unknown locale: English
    assert "Approvals waiting for you" in pl.text


def test_ai_paragraph_is_labelled_and_placed_first_and_unsubscribe_is_last():
    out = render_digest(
        _items(), locale="en", today=TODAY, ai_summary="Two things are late.", unsubscribe_url="https://x/u?t=1"
    )
    lines = out.text.splitlines()
    assert lines[0].startswith("AI summary")
    assert lines[1] == "Two things are late."
    assert lines[-1].endswith("https://x/u?t=1")


def test_whatsapp_compact_form_is_one_short_line():
    out = render_digest(_items(), locale="en", today=TODAY)
    assert "\n" not in out.compact and len(out.compact) <= 900
    assert "Tower: 3" in out.compact


# ── Database ────────────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def ctx():
    async with transactional_session() as s:
        user = User(id=uuid.uuid4(), email=f"u-{uuid.uuid4().hex[:6]}@test.io", hashed_password="x", full_name="U")
        other = User(id=uuid.uuid4(), email=f"o-{uuid.uuid4().hex[:6]}@test.io", hashed_password="x", full_name="O")
        s.add_all([user, other])
        await s.flush()
        project = Project(
            id=uuid.uuid4(), name="Tower", currency="EUR", status="active", owner_id=user.id, metadata_={}
        )
        s.add(project)
        await s.commit()
        yield {"s": s, "user": user, "other": other, "project": project}


@pytest.fixture
def sent(monkeypatch):
    """Capture every connector / mail send instead of touching the network."""
    log: list[tuple[str, str, str]] = []

    async def fake_connector(config, title, message, action_url):
        log.append((config.integration_type, title, message))
        return True

    async def fake_email(session, user_id, digest, *, locale, base_url, unsubscribe_url):
        log.append(("email", digest.subject, digest.text))
        return True

    monkeypatch.setattr(digest_senders, "send_to_connector", fake_connector)
    monkeypatch.setattr(digest_senders, "send_email", fake_email)
    return log


async def _connector(s, user, kind, project_id=None):
    row = IntegrationConfig(user_id=user.id, project_id=project_id, integration_type=kind, name=kind, config={})
    s.add(row)
    await s.flush()
    return row


def _approval(project):
    return DigestItem(
        category="approval_waiting",
        title="Pay app",
        project_id=str(project.id),
        entity_type="approval",
        entity_id=str(uuid.uuid4()),
        since=NOW - timedelta(days=2),
    )


@pytest.mark.asyncio
async def test_enqueue_queues_only_for_enabled_recipients_and_dedupes(ctx):
    s, user, other, project = ctx["s"], ctx["user"], ctx["other"], ctx["project"]
    svc = DigestService(s)
    await svc.upsert_setting(user.id, enabled=True, channels=["email"])
    item = _approval(project)
    added = await svc.enqueue_event(
        event_type="approval_routes.instance.started", item=item, recipient_ids=[user.id, other.id]
    )
    assert added == 1  # `other` has no digest on
    again = await svc.enqueue_event(event_type="approval_routes.instance.started", item=item, recipient_ids=[user.id])
    assert again == 0
    rows = (
        (await s.execute(select(NotificationDigestQueue).where(NotificationDigestQueue.channel == "digest")))
        .scalars()
        .all()
    )
    assert len(rows) == 1 and rows[0].project_id == project.id and rows[0].category == "approval_waiting"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["telegram", "slack", "teams", "discord", "whatsapp"])
async def test_personal_digest_goes_through_each_messenger(ctx, sent, kind):
    s, user, project = ctx["s"], ctx["user"], ctx["project"]
    svc = DigestService(s)
    setting = await svc.upsert_setting(user.id, enabled=True, channels=[kind])
    await _connector(s, user, kind)
    await svc.enqueue_event(
        event_type="approval_routes.instance.started", item=_approval(project), recipient_ids=[user.id]
    )
    result = await svc.deliver_user(setting, now=NOW)
    assert result["sent"] and result["channels"] == {kind: True}
    assert [k for k, _t, _m in sent] == [kind]
    message = sent[0][2]
    if kind == "whatsapp":
        assert "\n" not in message
    else:
        assert "Tower" in message and "Approvals waiting for you" in message
    # The row is consumed: a second delivery finds nothing to say.
    again = await svc.deliver_user(setting, now=NOW + timedelta(days=1))
    assert again["reason"] == "empty"


@pytest.mark.asyncio
async def test_email_and_inapp_channels_and_a_failing_one_does_not_block_the_rest(ctx, sent, monkeypatch):
    s, user, project = ctx["s"], ctx["user"], ctx["project"]
    svc = DigestService(s)
    setting = await svc.upsert_setting(user.id, enabled=True, channels=["email", "inapp", "telegram"])
    # No telegram connector exists: that channel reports False, the others still go out.
    await svc.enqueue_event(event_type="x", item=_approval(project), recipient_ids=[user.id])
    result = await svc.deliver_user(setting, now=NOW)
    assert result["channels"] == {"email": True, "inapp": True, "telegram": False}
    assert result["sent"] is True
    bell = (await s.execute(select(Notification).where(Notification.user_id == user.id))).scalars().all()
    assert len(bell) == 1 and bell[0].notification_type == "notifications.digest"


@pytest.mark.asyncio
async def test_rows_stay_pending_when_no_channel_accepts(ctx, sent):
    s, user, project = ctx["s"], ctx["user"], ctx["project"]
    svc = DigestService(s)
    setting = await svc.upsert_setting(user.id, enabled=True, channels=["slack"])  # no connector
    await svc.enqueue_event(event_type="x", item=_approval(project), recipient_ids=[user.id])
    result = await svc.deliver_user(setting, now=NOW)
    assert result["sent"] is False
    pending = (
        (await s.execute(select(NotificationDigestQueue).where(NotificationDigestQueue.sent_at.is_(None))))
        .scalars()
        .all()
    )
    assert len(pending) == 1


@pytest.mark.asyncio
async def test_run_due_respects_quiet_hours_then_sends(ctx, sent):
    s, user, project = ctx["s"], ctx["user"], ctx["project"]
    svc = DigestService(s)
    await svc.upsert_setting(
        user.id, enabled=True, channels=["email"], timezone="UTC", send_hour=6, quiet_start=22, quiet_end=8
    )
    await svc.enqueue_event(event_type="x", item=_approval(project), recipient_ids=[user.id])
    assert (await svc.run_due(datetime(2026, 12, 1, 7, 0, tzinfo=UTC)))["users"] == 0
    assert sent == []
    assert (await svc.run_due(datetime(2026, 12, 1, 8, 0, tzinfo=UTC)))["users"] == 1
    assert [k for k, _t, _m in sent] == ["email"]
    # Same day, not again.
    assert (await svc.run_due(datetime(2026, 12, 1, 9, 0, tzinfo=UTC)))["users"] == 0


@pytest.mark.asyncio
async def test_project_digest_posts_to_the_project_chat_only(ctx, sent):
    s, user, other, project = ctx["s"], ctx["user"], ctx["other"], ctx["project"]
    svc = DigestService(s)
    personal = await _connector(s, user, "slack")  # personal: must not receive the project digest
    room = await _connector(s, other, "teams", project_id=project.id)
    ps = await svc.upsert_project_setting(project.id, user.id, enabled=True, integration_ids=[personal.id, room.id])
    assert ps.integration_ids == [str(room.id)]
    item = DigestItem(
        category="document_published",
        title="A-101 P02",
        project_id=str(project.id),
        entity_type="cde_revision",
        entity_id="rev1",
    )
    assert (
        await svc.enqueue_event(event_type="cde.revision.published", item=item, recipient_ids=[], actor_id=user.id) == 1
    )
    result = await svc.deliver_project(ps, now=NOW)
    assert result["sent"] and result["accepted"] == 1
    assert [k for k, _t, _m in sent] == ["teams"]
    assert "Documents published" in sent[0][2] and sent[0][1].startswith("Project digest: Tower")


@pytest.mark.asyncio
async def test_test_digest_leaves_queue_and_schedule_untouched(ctx, sent):
    s, user, project = ctx["s"], ctx["user"], ctx["project"]
    svc = DigestService(s)
    setting = await svc.upsert_setting(user.id, enabled=True, channels=["email"])
    await svc.enqueue_event(event_type="x", item=_approval(project), recipient_ids=[user.id])
    result = await svc.deliver_user(setting, now=NOW, test=True)
    assert result["sent"] and "Test digest" in sent[0][2]
    assert setting.last_sent_at is None
    pending = (
        (await s.execute(select(NotificationDigestQueue).where(NotificationDigestQueue.sent_at.is_(None))))
        .scalars()
        .all()
    )
    assert len(pending) == 1


@pytest.mark.asyncio
async def test_unsubscribe_token_switches_the_digest_off(ctx):
    s, user = ctx["s"], ctx["user"]
    svc = DigestService(s)
    setting = await svc.upsert_setting(user.id, enabled=True)
    assert await svc.unsubscribe("nope-nope-nope") is False
    assert await svc.unsubscribe(setting.unsubscribe_token) is True
    assert setting.enabled is False


@pytest.mark.asyncio
async def test_unsubscribe_page_speaks_the_readers_language(ctx):
    from app.modules.notifications.digest_router import unsubscribe, unsubscribe_page

    s, user = ctx["s"], ctx["user"]
    user.locale = "de"
    await s.flush()
    setting = await DigestService(s).upsert_setting(user.id, enabled=True)

    page = (await unsubscribe_page(s, setting.unsubscribe_token)).body.decode()
    done = (await unsubscribe(s, setting.unsubscribe_token)).body.decode()

    assert "Diese Zusammenfassung abbestellen" in page and "Unsubscribe" not in page
    assert "Diese Zusammenfassung abbestellen" in done
    assert "Unsubscribe from this digest" in (await unsubscribe_page(s, "unknown-token")).body.decode()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["telegram", "slack"])
async def test_per_event_preference_supports_messenger_channels(ctx, sent, kind):
    s, user = ctx["s"], ctx["user"]
    await _connector(s, user, kind)
    svc = NotificationService(s)
    await svc.set_preference(user.id, "rfi.assigned", kind, enabled=True, digest="realtime")
    payload = {
        "title_key": "notifications.rfi.assigned.title",
        "body_key": "notifications.rfi.assigned.body",
        "body_context": {"code": "RFI-1", "title": "Beam"},
    }
    assert await svc.enqueue_or_dispatch("rfi.assigned", user.id, payload, channel=kind) == "dispatched"
    assert [k for k, _t, _m in sent] == [kind]
    # Hourly: queued, then the flush for that channel delivers one combined message.
    await svc.set_preference(user.id, "rfi.assigned", kind, enabled=True, digest="hourly")
    assert await svc.enqueue_or_dispatch("rfi.assigned", user.id, payload, channel=kind) == "queued"
    assert await svc.flush_digest_queue(kind, before=datetime.now(UTC) + timedelta(hours=2)) == 1
    assert [k for k, _t, _m in sent] == [kind, kind]


# ── AI summary ──────────────────────────────────────────────────────────────


def _llm(text):
    return ScriptedLLM([{"type": "final", "text": text}], tokens_per_call=10)


@pytest.mark.asyncio
async def test_ai_summary_is_returned_when_grounded(ctx):
    s, user, project = ctx["s"], ctx["user"], ctx["project"]
    items = [_approval(project)]
    out = await digest_ai.summarise(
        s,
        user.id,
        items,
        locale="en",
        today_iso="2026-12-01",
        llm=_llm("One approval is waiting on the Tower project."),
    )
    assert out is not None and out.grounding == 1.0 and out.tokens == 10


@pytest.mark.asyncio
async def test_ai_summary_with_an_invented_number_falls_back(ctx):
    s, user, project = ctx["s"], ctx["user"], ctx["project"]
    out = await digest_ai.summarise(
        s,
        user.id,
        [_approval(project)],
        locale="en",
        today_iso="2026-12-01",
        llm=_llm("There are 17 approvals waiting."),
    )
    assert out is None


def test_digits_inside_an_id_do_not_ground_a_number():
    facts = '{"ref": "a17f-0017-4c17-x17", "count": 1}'
    assert digest_ai.grounding_score("There are 17 approvals waiting.", facts) == 0.0
    assert digest_ai.grounding_score("1 approval waiting.", facts) == 1.0


@pytest.mark.asyncio
async def test_ai_summary_without_a_provider_falls_back_and_digest_stays_deterministic(ctx, sent, monkeypatch):
    s, user, project = ctx["s"], ctx["user"], ctx["project"]

    async def no_llm(session, user_id):
        return None

    monkeypatch.setattr("app.modules.ai_agents.service._resolve_production_llm", no_llm)
    svc = DigestService(s)
    setting = await svc.upsert_setting(user.id, enabled=True, channels=["email"], ai_summary=True)
    await svc.enqueue_event(event_type="x", item=_approval(project), recipient_ids=[user.id])
    result = await svc.deliver_user(setting, now=NOW)
    assert result["sent"]
    assert "AI summary" not in sent[0][2] and "Approvals waiting for you" in sent[0][2]


@pytest.mark.asyncio
async def test_halted_project_is_kept_out_of_the_ai_input(ctx):
    s, user, project = ctx["s"], ctx["user"], ctx["project"]
    s.add(ProjectAgentGuard(project_id=project.id, halted=True, reason="stop"))
    await s.flush()
    llm = _llm("Nothing.")
    out = await digest_ai.summarise(s, user.id, [_approval(project)], locale="en", today_iso="2026-12-01", llm=llm)
    assert out is None and llm.calls == 0


@pytest.mark.asyncio
async def test_ai_summary_is_labelled_in_the_sent_digest(ctx, sent, monkeypatch):
    s, user, project = ctx["s"], ctx["user"], ctx["project"]

    async def llm_bridge(session, user_id):
        return _llm("One approval is waiting.")

    monkeypatch.setattr("app.modules.ai_agents.service._resolve_production_llm", llm_bridge)
    svc = DigestService(s)
    setting = await svc.upsert_setting(user.id, enabled=True, channels=["email"], ai_summary=True)
    await svc.enqueue_event(event_type="x", item=_approval(project), recipient_ids=[user.id])
    await svc.deliver_user(setting, now=NOW)
    assert sent[0][2].startswith("AI summary (a suggestion")
    assert "One approval is waiting." in sent[0][2]


# ── Router handlers ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_settings_endpoints_validate_and_round_trip(ctx):
    from pydantic import ValidationError

    from app.modules.notifications import digest_router
    from app.modules.notifications.schemas import DigestSettingRequest, PreferenceRequest

    s, user = ctx["s"], ctx["user"]
    with pytest.raises(ValidationError):
        DigestSettingRequest(channels=["carrier-pigeon"])
    with pytest.raises(ValidationError):
        DigestSettingRequest(timezone="Mars/Olympus")
    with pytest.raises(ValidationError):
        DigestSettingRequest(quiet_start=24)
    assert PreferenceRequest(event_type="rfi.assigned", channel="whatsapp").channel == "whatsapp"

    body = DigestSettingRequest(
        enabled=True, channels=["email", "slack"], quiet_start=22, quiet_end=7, timezone="Asia/Dubai"
    )
    out = await digest_router.put_digest_settings(body, str(user.id), s)
    assert out.channels == ["email", "slack"] and out.quiet_start == 22 and out.timezone == "Asia/Dubai"
    # Clearing quiet hours with explicit nulls.
    cleared = await digest_router.put_digest_settings(
        DigestSettingRequest(quiet_start=None, quiet_end=None), str(user.id), s
    )
    assert cleared.quiet_start is None and cleared.enabled is True


@pytest.mark.asyncio
async def test_unsubscribe_endpoint_needs_a_valid_token(ctx):
    from fastapi import HTTPException

    from app.modules.notifications import digest_router

    s, user = ctx["s"], ctx["user"]
    setting = await DigestService(s).upsert_setting(user.id, enabled=True)
    page = await digest_router.unsubscribe_page(s, token=setting.unsubscribe_token)
    assert b"<form" in page.body and setting.enabled is True  # a GET changes nothing
    with pytest.raises(HTTPException) as err:
        await digest_router.unsubscribe(s, token="does-not-exist")
    assert err.value.status_code == 404
    await digest_router.unsubscribe(s, token=setting.unsubscribe_token)
    assert setting.enabled is False


# ── Validation rules ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_validation_rules_flag_unreachable_digests(ctx):
    from app.core.validation.engine import ValidationContext
    from app.modules.notifications.validators import (
        ProjectDigestConnectorsAreOwn,
        ProjectDigestHasConnectors,
        UserDigestChannelsReachable,
        build_digest_payload,
    )

    s, user, other, project = ctx["s"], ctx["user"], ctx["other"], ctx["project"]
    svc = DigestService(s)
    await svc.upsert_setting(user.id, enabled=True, channels=["telegram"])
    ps = await svc.upsert_project_setting(project.id, user.id, enabled=True)
    foreign = await _connector(s, other, "slack", project_id=uuid.uuid4())
    ps.integration_ids = [str(foreign.id)]  # bypasses the service filter on purpose
    await s.flush()

    payload = await build_digest_payload(s, project_id=project.id, user_id=user.id)
    c = ValidationContext(data=payload)
    assert not (await ProjectDigestHasConnectors().validate(c))[0].passed
    assert not (await ProjectDigestConnectorsAreOwn().validate(c))[0].passed
    assert not (await UserDigestChannelsReachable().validate(c))[0].passed

    await _connector(s, user, "telegram")
    good = await build_digest_payload(s, project_id=None, user_id=user.id)
    assert (await UserDigestChannelsReachable().validate(ValidationContext(data=good)))[0].passed


# ── Project reach ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_digest_leaves_out_projects_the_reader_cannot_open(ctx, sent):
    # A row queued for someone outside the project (a stale follower, a member
    # removed since) must not mail that project's news.
    s, user, other, project = ctx["s"], ctx["user"], ctx["other"], ctx["project"]
    svc = DigestService(s)
    setting = await svc.upsert_setting(other.id, enabled=True, channels=["email"])
    await svc.enqueue_event(event_type="x", item=_approval(project), recipient_ids=[other.id])

    result = await svc.deliver_user(setting, now=NOW)

    assert result["reason"] == "empty" and sent == []
    pending = (
        (
            await s.execute(
                select(NotificationDigestQueue).where(
                    NotificationDigestQueue.user_id == other.id, NotificationDigestQueue.sent_at.is_(None)
                )
            )
        )
        .scalars()
        .all()
    )
    assert pending == []  # spent, not re-read on every run

    owner_setting = await svc.upsert_setting(user.id, enabled=True, channels=["email"])
    await svc.enqueue_event(event_type="x", item=_approval(project), recipient_ids=[user.id])
    assert (await svc.deliver_user(owner_setting, now=NOW))["sent"] is True


@pytest.mark.asyncio
async def test_following_a_project_needs_access_to_it(ctx):
    from fastapi import HTTPException

    from app.modules.notifications.digest_router import put_digest_settings
    from app.modules.notifications.schemas import DigestSettingRequest

    s, user, other, project = ctx["s"], ctx["user"], ctx["other"], ctx["project"]
    with pytest.raises(HTTPException) as denied:
        await put_digest_settings(DigestSettingRequest(enabled=True, project_ids=[project.id]), str(other.id), s)
    assert denied.value.status_code == 404
    assert await DigestService(s).get_setting(other.id) is None

    saved = await put_digest_settings(DigestSettingRequest(enabled=True, project_ids=[project.id]), str(user.id), s)
    assert saved.project_ids == [str(project.id)]


@pytest.mark.asyncio
async def test_hourly_queue_flush_leaves_out_projects_the_reader_lost(ctx, monkeypatch):
    from app.modules.notifications import service as notif_service

    published: list[dict] = []

    async def capture(name, data, source_module="oe_notifications"):
        published.append(data)

    monkeypatch.setattr(notif_service, "_safe_publish", capture)
    s, user, other, project = ctx["s"], ctx["user"], ctx["other"], ctx["project"]
    svc = NotificationService(s)
    in_project = {"title_key": "t", "body_context": {}, "project_id": str(project.id)}
    no_project = {"title_key": "t", "body_context": {}}
    for uid in (user.id, other.id):
        await svc.set_preference(uid, "rfi.assigned", "email", enabled=True, digest="hourly")
        await svc.enqueue_or_dispatch("rfi.assigned", uid, in_project, channel="email")
    await svc.enqueue_or_dispatch("rfi.assigned", other.id, no_project, channel="email")

    await svc.flush_digest_queue("email", before=datetime.now(UTC) + timedelta(hours=2))

    by_user = {d["user_id"]: d["payload"]["events"] for d in published}
    assert [e["payload"].get("project_id") for e in by_user[str(user.id)]] == [str(project.id)]
    # `other` is not on the project: only the project-free entry is mailed.
    assert [e["payload"].get("project_id") for e in by_user[str(other.id)]] == [None]
    pending = (await s.execute(select(NotificationDigestQueue).where(NotificationDigestQueue.sent_at.is_(None)))).all()
    assert pending == []
