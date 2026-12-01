# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Digest content: items, grouping per project, deterministic text.

Pure: no database, no clock (``today`` is a parameter). The deterministic text
is the digest; an AI paragraph, when there is one, is added above it and
labelled, never mixed into the list.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from app.modules.notifications.digest_i18n import dt

#: Render order. An approval someone is waiting on comes first.
CATEGORIES: tuple[str, ...] = (
    "approval_waiting",
    "issue_overdue",
    "issue_new",
    "ncr_due",
    "instruction_due",
    "opening_request",
    "meeting_action_due",
    "document_published",
)

#: Delivery channels a person may pick. ``inapp`` and ``email`` are built in;
#: the rest post through the person's connector on the Integrations page.
MESSENGER_CHANNELS: tuple[str, ...] = ("telegram", "slack", "teams", "discord", "whatsapp")
DIGEST_CHANNELS: tuple[str, ...] = ("email", "inapp", *MESSENGER_CHANNELS)

MAX_PER_GROUP = 8
_MAX_MESSAGE_CHARS = 3500
_MAX_COMPACT_CHARS = 900


@dataclass
class DigestItem:
    """One line of a digest."""

    category: str
    title: str
    project_id: str | None = None
    project_name: str = ""
    ref: str = ""
    url: str | None = None
    entity_type: str = ""
    entity_id: str = ""
    due: date | None = None
    since: datetime | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> tuple[str, str]:
        return (self.entity_type, self.entity_id or self.title)

    def to_payload(self) -> dict[str, Any]:
        """JSON form stored on a queue row."""
        return {
            "title": self.title,
            "ref": self.ref,
            "url": self.url,
            "entity_type": self.entity_type,
            "entity_id": self.entity_id,
            "project_name": self.project_name,
            "due": self.due.isoformat() if self.due else None,
            "since": self.since.isoformat() if self.since else None,
            "extra": self.extra,
        }

    @classmethod
    def from_payload(cls, category: str, project_id: uuid.UUID | str | None, data: dict[str, Any]) -> DigestItem:
        due = _parse_date(data.get("due"))
        since = None
        if data.get("since"):
            try:
                since = datetime.fromisoformat(str(data["since"]))
            except ValueError:
                since = None
        return cls(
            category=category,
            title=str(data.get("title") or ""),
            project_id=str(project_id) if project_id else None,
            project_name=str(data.get("project_name") or ""),
            ref=str(data.get("ref") or ""),
            url=data.get("url"),
            entity_type=str(data.get("entity_type") or ""),
            entity_id=str(data.get("entity_id") or ""),
            due=due,
            since=since,
            extra=data.get("extra") or {},
        )


@dataclass
class RenderedDigest:
    """A digest ready to send: subject, full text, one-line form, count."""

    subject: str
    text: str
    compact: str
    count: int
    ai_summary: str | None = None


def _parse_date(value: Any) -> date | None:
    """A date out of a ``date``, ISO text (date or datetime) or ``None``."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not value:
        return None
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})", str(value))
    if not match:
        return None
    try:
        return date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return None


def parse_due(value: Any) -> date | None:
    """Public alias of the lenient date parser used by the collectors."""
    return _parse_date(value)


def dedupe(items: list[DigestItem]) -> list[DigestItem]:
    """First occurrence wins; a record appears once in a digest."""
    seen: set[tuple[str, str]] = set()
    out: list[DigestItem] = []
    for item in items:
        if item.key in seen:
            continue
        seen.add(item.key)
        out.append(item)
    return out


def group_items(items: list[DigestItem]) -> list[tuple[str, str, list[tuple[str, list[DigestItem]]]]]:
    """Group per project, then per category in :data:`CATEGORIES` order.

    Returns ``[(project_id, project_name, [(category, [items])])]``; projects are
    sorted by name, items by due date then title.
    """
    by_project: dict[str, list[DigestItem]] = {}
    names: dict[str, str] = {}
    for item in items:
        pid = item.project_id or ""
        by_project.setdefault(pid, []).append(item)
        if item.project_name:
            names[pid] = item.project_name
    out = []
    for pid in sorted(by_project, key=lambda p: (names.get(p, "") == "", names.get(p, "").lower(), p)):
        groups = []
        for cat in CATEGORIES:
            rows = [i for i in by_project[pid] if i.category == cat]
            if rows:
                rows.sort(key=lambda i: (i.due or date.max, i.title.lower()))
                groups.append((cat, rows))
        if groups:
            out.append((pid, names.get(pid, ""), groups))
    return out


def _absolute(url: str | None, base_url: str) -> str | None:
    if not url:
        return None
    if url.startswith("/") and not url.startswith("//") and base_url:
        return base_url.rstrip("/") + url
    return url if url.startswith(("http://", "https://")) else None


def item_line(item: DigestItem, locale: str | None, today: date, base_url: str = "") -> str:
    """One bullet: ``[REF] title (due ..., N d overdue)`` plus a link."""
    notes: list[str] = []
    if item.due is not None:
        notes.append(dt("due_on", locale, date=item.due.isoformat()))
        if item.due < today:
            notes.append(dt("overdue", locale, days=(today - item.due).days))
    if item.category == "approval_waiting" and item.since is not None:
        waited = (today - item.since.date()).days
        if waited > 0:
            notes.append(dt("waiting", locale, days=waited))
    head = f"[{item.ref}] {item.title}" if item.ref else item.title
    line = f"- {head}"
    if notes:
        line += f" ({', '.join(notes)})"
    link = _absolute(item.url, base_url)
    return f"{line} {link}" if link else line


def render_digest(
    items: list[DigestItem],
    *,
    locale: str | None,
    today: date,
    base_url: str = "",
    project_name: str | None = None,
    ai_summary: str | None = None,
    unsubscribe_url: str | None = None,
    test: bool = False,
) -> RenderedDigest:
    """Deterministic digest text, grouped per project.

    ``project_name`` set means a project digest (one project, team chat);
    otherwise a personal digest. ``ai_summary`` is placed first under its label.
    """
    items = dedupe(items)
    count = len(items)
    lines: list[str] = []
    compact_parts: list[str] = []

    if test:
        lines += [dt("test", locale), ""]
    if ai_summary:
        lines += [dt("ai_label", locale) + ":", ai_summary.strip(), ""]
    if not items:
        lines.append(dt("empty_test", locale) if test else "")

    for _pid, name, groups in group_items(items):
        label = name or dt("no_project", locale)
        lines.append(label)
        for cat, rows in groups:
            lines.append(f"{dt('cat.' + cat, locale)} ({len(rows)})")
            for row in rows[:MAX_PER_GROUP]:
                lines.append(item_line(row, locale, today, base_url))
            if len(rows) > MAX_PER_GROUP:
                lines.append(dt("more", locale, count=len(rows) - MAX_PER_GROUP))
        lines.append("")
        total = sum(len(r) for _c, r in groups)
        compact_parts.append(f"{label}: {total}")

    if unsubscribe_url:
        lines.append(f"{dt('unsubscribe', locale)}: {unsubscribe_url}")

    text = "\n".join(lines).strip()
    if len(text) > _MAX_MESSAGE_CHARS:
        text = text[: _MAX_MESSAGE_CHARS - 3].rstrip() + "..."
    subject = (
        dt("subject_project", locale, project=project_name, count=count)
        if project_name
        else dt("subject_user", locale, count=count)
    )
    # WhatsApp templates take one short line without breaks: counts per
    # project, the AI line when there is one.
    compact = " | ".join(([ai_summary.strip().replace("\n", " ")] if ai_summary else []) + compact_parts)
    compact = (compact or subject)[:_MAX_COMPACT_CHARS]
    return RenderedDigest(subject=subject, text=text, compact=compact, count=count, ai_summary=ai_summary)
