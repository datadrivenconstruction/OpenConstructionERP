# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The permission matrix of the running server, as a file for the Rust front server.

With it come the settings both servers have to agree on and the ids of the signing keys.

The file lies next to ``permission_overrides.json``. It is removed before a change is published: a
reader that finds no file must ask this server. A file that could not be removed is told apart by
its fingerprint, which this server also states to the front server, from memory, on request.

The digests of ``registry_export`` are part of it once a front server has asked for the first time,
and with them the active country pack and the rule sets that run as the code ships them.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import os
import threading
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.permissions import PermissionRegistry

logger = logging.getLogger(__name__)

EXPORT_FILENAME = "permission_registry.json"
EXPORT_VERSION = 1
#: A random text in the data directory: the front server sees the same files when it reads it too.
STORAGE_MARKER = ".oe-storage-id"
#: The front server asks with the first header and is answered with the second.
ASK_HEADER = "X-OE-Front"
FINGERPRINT_HEADER = "X-OE-Permissions"

_lock = threading.Lock()
_registry: PermissionRegistry | None = None
_pending = False
_registries: dict[str, str] | None = None
_reading: asyncio.Task[None] | None = None
#: The rule sets as last written. Nobody tells this module when a rule is registered.
_rule_sets: list[str] = []


def export_path() -> Path:
    """Where the matrix is exported to."""
    from app.core.permission_overrides import _data_dir

    return _data_dir() / EXPORT_FILENAME


def discard() -> None:
    """Remove the file, so that nobody relies on a matrix that is about to change."""
    with _lock:
        try:
            export_path().unlink(missing_ok=True)
        except OSError:
            logger.exception("The exported permission matrix could not be removed")


def _active_pack() -> str | None:
    """The slug of the pack that is applied, ``"?"`` when that cannot be told."""
    from app.core.partner_pack.discovery import get_active_pack

    try:
        pack = get_active_pack()
    except Exception:
        logger.exception("The active pack could not be read, the front server leaves its answers to this server")
        return "?"
    return None if pack is None else pack.slug


def _shipped_rule_sets() -> list[str]:
    from app.core.validation.front_rules import as_shipped

    try:
        return as_shipped()
    except Exception:
        logger.exception("The rule sets could not be compared, the front server leaves them to this server")
        return []


def _storage(settings: Any) -> dict[str, Any] | None:
    """Where this server keeps files, so that the front server reads and writes the same ones."""
    from app.core import upload_limits
    from app.core.demo_seed import resolve_data_dir as resolve_settings_dir
    from app.core.storage import legacy_cwd_uploads_dir, resolve_data_dir, safe_data_roots

    try:
        data = resolve_data_dir().resolve()
        marker = data / STORAGE_MARKER
        if not marker.is_file():
            data.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(FileExistsError), marker.open("x", encoding="ascii") as handle:
                handle.write(uuid.uuid4().hex)
        return {
            "backend": settings.storage_backend,
            "data_dir": str(data),
            "cwd_uploads": str(legacy_cwd_uploads_dir().resolve()),
            "roots": [str(root) for root in safe_data_roots()],
            "marker": marker.read_text(encoding="ascii").strip(),
            "limits_file": str(resolve_settings_dir().resolve() / upload_limits.FILENAME),
            "ceiling": settings.max_request_body_bytes,
            "block_uploads": bool(settings.demo_block_uploads),
        }
    except (OSError, ValueError):
        logger.warning("The data directory cannot be told, the front server leaves files to this server", exc_info=True)
        return None


def _content(registry: PermissionRegistry) -> dict[str, Any]:
    from app.config import get_settings
    from app.core import permission_overrides
    from app.core.demo_heavy import demo_heavy_disabled
    from app.core.jwt_keys import verification_keys

    settings = get_settings()
    content: dict[str, Any] = {
        "version": EXPORT_VERSION,
        "app_version": settings.app_version,
        "overrides_mtime_ns": permission_overrides.applied_mtime_ns(),
        "permissions": {key: role.value for key, role in sorted(registry.minimum_roles().items())},
        "key_ids": [key_id for key_id, _secret in verification_keys(settings)],
        "settings": {
            "jwt_algorithm": settings.jwt_algorithm,
            "row_level_security": bool(settings.rls_enforce),
            "demo_read_only": bool(settings.demo_read_only),
            "trusted_proxies": settings.trusted_proxies,
            "heavy_disabled": demo_heavy_disabled(),
            "storage": _storage(settings),
        },
        "registries": _registries,
        "active_pack": None if _registries is None else _active_pack(),
        "rule_sets": [] if _registries is None else _shipped_rule_sets(),
    }
    # Keyed, so that it tells a stranger nothing about the matrix.
    text = "oe-permissions:" + json.dumps(content, sort_keys=True)
    digest = hmac.new(settings.jwt_secret.encode(), text.encode(), hashlib.sha256)
    return {**content, "fingerprint": digest.hexdigest()[:32]}


def running_fingerprint() -> str | None:
    """The fingerprint of the matrix in memory, whatever the file says."""
    if _registry is None:
        return None
    _read_registries()
    content = _content(_registry)
    if content["rule_sets"] != _rule_sets:
        republish()
    return content["fingerprint"]


def _read_registries() -> None:
    """Hash the exported registries, once and beside the requests. Without a front server nobody needs them."""
    global _reading
    if _reading is not None:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    async def read() -> None:
        global _registries
        from app.core import registry_export

        try:
            _registries = await asyncio.to_thread(registry_export.digests)
        except Exception:
            logger.exception("The registries could not be read, the front server leaves them to this server")
            return
        republish()

    _reading = loop.create_task(read())


def write(registry: PermissionRegistry) -> None:
    """Write the matrix as it is now, by temporary file and rename."""
    global _rule_sets
    with _lock:
        payload = _content(registry)
        _rule_sets = payload["rule_sets"]
        try:
            path = export_path()
            tmp = path.with_name(f"{EXPORT_FILENAME}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
            tmp.replace(path)
        except OSError:
            logger.exception("The permission matrix could not be exported")


def install(registry: PermissionRegistry) -> None:
    """Export the matrix now and again after every change."""
    global _registry
    _registry = registry
    registry.on_change = republish
    write(registry)


def republish() -> None:
    """The matrix or its stored overrides changed: remove the file now, write it once settled."""
    global _pending
    if _registry is None:
        return
    discard()
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        write(_registry)
        return
    if not _pending:
        _pending = True
        loop.call_soon(_settle)


def _settle() -> None:
    global _pending
    _pending = False
    if _registry is not None:
        write(_registry)
