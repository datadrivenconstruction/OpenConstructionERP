# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Persistent overrides of the permission matrix.

The admin matrix (``PATCH /admin/permissions/{key}`` and the presets) changes
the in-memory :class:`~app.core.permissions.PermissionRegistry`. Modules
re-register their default ``min_role`` on every boot, so without this store a
tightened permission silently reverted to its default after a restart.

Overrides live in ``permission_overrides.json`` next to ``module_states.json``
and are re-applied once all modules have registered their permissions.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING

from app.core.permissions import Role

if TYPE_CHECKING:
    from app.core.permissions import PermissionRegistry

logger = logging.getLogger(__name__)

OVERRIDES_FILENAME = "permission_overrides.json"


def _data_dir() -> Path:
    from app.core.module_state import _resolve_data_dir

    return _resolve_data_dir(None)


def _overrides_path() -> Path:
    return _data_dir() / OVERRIDES_FILENAME


def _is_admin_only_key(permission: str) -> bool:
    return permission == "permissions.admin" or permission.startswith("system.permissions.")


def load_permission_overrides() -> dict[str, Role]:
    """Read the stored overrides; unreadable files and unknown roles are skipped."""
    path = _overrides_path()
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.exception("Could not read permission overrides at %s", path)
        return {}
    if not isinstance(raw, dict):
        return {}
    overrides: dict[str, Role] = {}
    for key, value in raw.items():
        try:
            overrides[str(key)] = Role(str(value))
        except ValueError:
            logger.warning("Ignoring permission override %s with unknown role %r", key, value)
    return overrides


def record_permission_overrides(changes: dict[str, Role]) -> None:
    """Merge ``changes`` into the stored overrides (atomic write).

    Raises:
        OSError: when the file cannot be written, so the caller can tell the
            admin the change will not survive a restart.
    """
    if not changes:
        return
    stored = load_permission_overrides()
    stored.update(changes)
    path = _overrides_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    payload = {key: role.value for key, role in sorted(stored.items())}
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    mark_written()


def apply_permission_overrides(registry: PermissionRegistry) -> int:
    """Re-apply stored overrides to ``registry``; returns how many were applied.

    Keys no longer registered are skipped (a module was removed or disabled),
    and admin-only keys are never lowered below admin, mirroring the matrix
    endpoint's lockout guard.
    """
    applied = 0
    for key, role in load_permission_overrides().items():
        if not registry.has(key):
            continue
        if _is_admin_only_key(key) and role is not Role.ADMIN:
            continue
        if registry.get_min_role(key) != role:
            registry.set_min_role(key, role)
        applied += 1
    return applied


#: Seconds between two checks of the file's mtime on the request path.
REFRESH_INTERVAL_SECONDS = 1.0
_last_check = 0.0
_seen_mtime_ns: int | None = None


def applied_mtime_ns() -> int | None:
    """The mtime of the overrides file this worker last applied or wrote, if there was one."""
    return _seen_mtime_ns


def _announce() -> None:
    from app.core.permission_export import republish

    republish()


def _current_mtime_ns() -> int | None:
    try:
        return _overrides_path().stat().st_mtime_ns
    except OSError:
        return None


def refresh_if_changed(registry: PermissionRegistry, *, force: bool = False) -> bool:
    """Re-apply overrides when the file changed since this worker last applied it.

    One ``stat`` at most every :data:`REFRESH_INTERVAL_SECONDS`, so other
    workers converge on a matrix edit without a restart. Returns True when
    overrides were re-applied.
    """
    global _last_check, _seen_mtime_ns
    now = time.monotonic()
    if not force and now - _last_check < REFRESH_INTERVAL_SECONDS:
        return False
    _last_check = now
    mtime = _current_mtime_ns()
    if mtime is None or mtime == _seen_mtime_ns:
        return False
    _seen_mtime_ns = mtime
    apply_permission_overrides(registry)
    _announce()
    return True


def install_refresh(registry: PermissionRegistry) -> None:
    """Apply stored overrides now and keep them in sync on every matrix read."""
    global _seen_mtime_ns
    apply_permission_overrides(registry)
    _seen_mtime_ns = _current_mtime_ns()
    registry.refresh_hook = refresh_if_changed


def mark_written() -> None:
    """Remember this worker's own write so it does not re-apply what it just set."""
    global _seen_mtime_ns
    _seen_mtime_ns = _current_mtime_ns()
    _announce()
