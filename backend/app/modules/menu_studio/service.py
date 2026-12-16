# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Menu Studio business logic: publish, restore, import with a dry-run diff,
templates, the caller's effective menu and personal settings.

The pure helpers (:func:`sanitise`, :func:`diff_menus`, :func:`effective_menu`)
carry the rules the router and the tests share; the service adds storage.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.validation.engine import RuleResult, Severity
from app.modules.menu_studio.models import MenuTemplate, MenuVersion
from app.modules.menu_studio.repository import MenuRepository
from app.modules.menu_studio.schemas import (
    MENU_ROLES,
    Finding,
    MenuDiff,
    MenuPayload,
    PersonalMenu,
)
from app.modules.menu_studio.validators import CORE_ROUTES, check_menu, known_module_keys

#: Key under ``User.metadata_`` where personal menu settings live.
PERSONAL_KEY = "menu_studio"


class MenuStudioError(Exception):
    """A rejected request; ``status`` is the HTTP status the router returns."""

    def __init__(self, status: int, message: str, findings: list[Finding] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.findings = findings or []


def finding(r: RuleResult) -> Finding:
    """Rule result as the API returns it."""
    return Finding(
        rule_id=r.rule_id, severity=r.severity.value, message=r.message, suggestion=r.suggestion, details=r.details
    )


def sanitise(doc: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Drop rows of unknown modules and role adds; return the clean document and skipped routes.

    Role views only narrow the company menu, so ``add`` is always emptied. A
    role ``remove`` naming a route not in the menu is dropped too: it would
    narrow nothing and read like a live rule. Dashboard and Projects are the way
    back, so no role view hides them.
    """
    known = known_module_keys()
    items = [dict(i) for i in doc.get("items") or []]
    skipped = [str(i["route"]) for i in items if i.get("module") and i["module"] not in known]
    kept = [i for i in items if str(i["route"]) not in skipped]
    routes = {str(i["route"]) for i in kept}
    roles = {
        r: {"add": [], "remove": [x for x in (o.get("remove") or []) if x in routes and x not in CORE_ROUTES]}
        for r, o in (doc.get("roles") or {}).items()
        if r in MENU_ROLES and isinstance(o, dict)
    }
    labels = {r: v for r, v in (doc.get("labels") or {}).items() if r in routes}
    clean = {**doc, "items": kept, "roles": roles, "labels": labels}
    return clean, skipped


def _ordered(doc: dict[str, Any] | None) -> dict[str, tuple[str, int]]:
    if not doc:
        return {}
    group_order = {g["id"]: int(g.get("order", 0)) for g in doc.get("groups") or []}
    rows = sorted(
        doc.get("items") or [],
        key=lambda i: (group_order.get(i.get("group"), 9_999), int(i.get("order", 0))),
    )
    return {str(i["route"]): (str(i.get("group")), pos) for pos, i in enumerate(rows)}


def diff_menus(before: dict[str, Any] | None, after: dict[str, Any], skipped: list[str] | None = None) -> MenuDiff:
    """Rows added, removed, renamed and moved between two documents."""
    old, new = _ordered(before), _ordered(after)
    old_labels = (before or {}).get("labels") or {}
    new_labels = after.get("labels") or {}
    common = [r for r in new if r in old]
    return MenuDiff(
        added=[r for r in new if r not in old],
        removed=[r for r in old if r not in new],
        renamed=sorted(
            r for r in set(old_labels) | set(new_labels) if r in new and old_labels.get(r) != new_labels.get(r)
        ),
        reordered=[r for r in common if old[r][0] != new[r][0] or _rank(old, common, r) != _rank(new, common, r)],
        skipped=list(skipped or []),
    )


def _rank(table: dict[str, tuple[str, int]], common: list[str], route: str) -> int:
    ranked = sorted(common, key=lambda r: table[r][1])
    return ranked.index(route)


def effective_menu(doc: dict[str, Any] | None, role: str | None) -> dict[str, Any] | None:
    """The company menu as one role sees it: the role's removals applied, never additions."""
    if not doc:
        return None
    override = (doc.get("roles") or {}).get(role or "") or {}
    removed = set(override.get("remove") or []) - set(CORE_ROUTES)
    if not removed:
        return doc
    return {**doc, "items": [i for i in doc.get("items") or [] if i.get("route") not in removed]}


class MenuStudioService:
    """Menu Studio operations for one caller (user + tenant)."""

    def __init__(self, session: AsyncSession, *, user_id: uuid.UUID, tenant_id: str) -> None:
        self.session = session
        self.repo = MenuRepository(session, tenant_id)
        self.user_id = user_id
        self.tenant_id = tenant_id

    async def validate(self, payload: MenuPayload) -> tuple[dict[str, Any], list[Finding], list[str]]:
        """Run the rules, refuse on errors, and return the clean document with warnings."""
        doc = payload.to_doc()
        failing = await check_menu(doc)
        findings = [finding(r) for r in failing]
        if any(r.severity == Severity.ERROR for r in failing):
            first = next(r for r in failing if r.severity == Severity.ERROR)
            raise MenuStudioError(422, first.message, findings)
        clean, skipped = sanitise(doc)
        return clean, findings, skipped

    async def live(self) -> MenuVersion | None:
        return await self.repo.live()

    async def publish(
        self, payload: MenuPayload, note: str = "", restored_from: int | None = None
    ) -> tuple[MenuVersion, list[Finding], MenuDiff]:
        """Validate and store a new live version."""
        clean, findings, skipped = await self.validate(payload)
        previous = await self.repo.live()
        row = MenuVersion(
            tenant_id=self.tenant_id,
            version=await self.repo.next_number(),
            payload=clean,
            note=note.strip()[:200],
            restored_from=restored_from,
            created_by=self.user_id,
        )
        await self.repo.add(row)
        return row, findings, diff_menus(previous.payload if previous else None, clean, skipped)

    async def restore(self, version_id: uuid.UUID) -> tuple[MenuVersion, list[Finding], MenuDiff]:
        """Publish an old version again as the newest one; history is never rewritten."""
        old = await self.repo.get_version(version_id)
        if old is None:
            raise MenuStudioError(404, "Menu version not found")
        payload = MenuPayload.model_validate(old.payload)
        return await self.publish(payload, note=f"Restored version {old.version}", restored_from=old.version)

    async def versions(self) -> list[tuple[MenuVersion, MenuDiff]]:
        """Newest first, each with its change against the version before it."""
        rows = await self.repo.versions()
        out: list[tuple[MenuVersion, MenuDiff]] = []
        for pos, row in enumerate(rows):
            before = rows[pos + 1].payload if pos + 1 < len(rows) else None
            out.append((row, diff_menus(before, row.payload)))
        return out

    async def import_menu(
        self, raw: dict[str, Any], *, dry_run: bool, note: str = ""
    ) -> tuple[bool, list[Finding], MenuDiff, dict[str, Any] | None, MenuVersion | None]:
        """Validate an exported document; dry run returns the diff, otherwise publish it."""
        try:
            payload = MenuPayload.model_validate(raw)
        except ValueError as exc:
            errors = getattr(exc, "errors", lambda: [])()
            findings = [
                Finding(
                    rule_id="menu_studio.import_shape",
                    severity=Severity.ERROR.value,
                    message=f"{'.'.join(str(p) for p in e.get('loc', ()))}: {e.get('msg')}",
                    details={"loc": [str(p) for p in e.get("loc", ())]},
                )
                for e in errors[:20]
            ] or [Finding(rule_id="menu_studio.import_shape", severity="error", message=str(exc)[:300])]
            return False, findings, MenuDiff(), None, None
        doc = payload.to_doc()
        failing = await check_menu(doc)
        findings = [finding(r) for r in failing]
        valid = not any(r.severity == Severity.ERROR for r in failing)
        clean, skipped = sanitise(doc)
        live = await self.repo.live()
        diff = diff_menus(live.payload if live else None, clean, skipped)
        if dry_run or not valid:
            return valid, findings, diff, clean if valid else None, None
        row, _, _ = await self.publish(payload, note=note or "Imported")
        return True, findings, diff, clean, row

    async def save_template(self, name: str, payload: MenuPayload) -> MenuTemplate:
        clean, _, _ = await self.validate(payload)
        row = MenuTemplate(tenant_id=self.tenant_id, name=name.strip(), payload=clean, created_by=self.user_id)
        await self.repo.add(row)
        return row

    async def templates(self) -> list[MenuTemplate]:
        return await self.repo.templates()

    async def delete_template(self, template_id: uuid.UUID) -> None:
        row = await self.repo.get_template(template_id)
        if row is None:
            raise MenuStudioError(404, "Template not found")
        await self.repo.delete(row)

    async def personal(self) -> PersonalMenu:
        from app.modules.users.models import User

        user = await self.session.get(User, self.user_id)
        raw = ((user.metadata_ or {}) if user else {}).get(PERSONAL_KEY) or {}
        try:
            return PersonalMenu.model_validate(raw)
        except ValueError:
            return PersonalMenu()

    async def save_personal(self, data: PersonalMenu) -> PersonalMenu:
        from app.modules.users.models import User

        if data.role is not None and data.role not in MENU_ROLES:
            raise MenuStudioError(422, f"Unknown role {data.role!r}")
        user = await self.session.get(User, self.user_id)
        if user is None:
            raise MenuStudioError(404, "User not found")
        metadata = dict(user.metadata_ or {})
        metadata[PERSONAL_KEY] = data.model_dump()
        user.metadata_ = metadata
        await self.session.flush()
        return data
