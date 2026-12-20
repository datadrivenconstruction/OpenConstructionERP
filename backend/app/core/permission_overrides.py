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
