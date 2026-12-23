"""Administrator settings: how large an upload of each kind may be.

Kept in ``<data-dir>/upload_limits.json``, the same no-migration pattern as
:mod:`app.core.app_branding`. Only values that differ from the default are stored.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, get_args

from app.config import get_settings
from app.core.demo_seed import resolve_data_dir
from app.core.upload_streaming import read_body_bounded, read_upload_bounded

if TYPE_CHECKING:
    from fastapi import Request, UploadFile

logger = logging.getLogger(__name__)

FILENAME = "upload_limits.json"
MB = 1024**2
MAX_LIMIT_BYTES = 4 * 1024**3

LimitKey = Literal["list", "estimate", "schedule", "model", "document", "map_image", "photo", "direct"]


class LimitSpec(NamedTuple):
    label: str
    default_bytes: int
    min_bytes: int = MB


LIMITS: dict[LimitKey, LimitSpec] = {
    "list": LimitSpec("Lists and messages", 50 * MB),
    "estimate": LimitSpec("Estimates and requirements", 100 * MB),
    "schedule": LimitSpec("Schedules", 200 * MB),
    "model": LimitSpec("Drawings and models", 500 * MB),
    "document": LimitSpec("Documents and attachments", 200 * MB),
    "map_image": LimitSpec("Map images", 100 * MB),
    "photo": LimitSpec("Photos", 50 * MB),
    # Large files arrive in 64 MB parts, so a lower limit would stop them all.
    "direct": LimitSpec("Direct storage uploads", 2048 * MB, 64 * MB),
}
assert set(LIMITS) == set(get_args(LimitKey))


def upper_bound() -> int:
    """The global request ceiling wins over these settings when it is lower."""
    ceiling = get_settings().max_request_body_bytes
    return min(MAX_LIMIT_BYTES, ceiling) if ceiling > 0 else MAX_LIMIT_BYTES


def _stored() -> dict[str, Any]:
    try:
        data = json.loads((resolve_data_dir() / FILENAME).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        logger.warning("Unreadable %s, using the default upload limits", FILENAME, exc_info=True)
        return {}
    return data if isinstance(data, dict) else {}


def _in_force(key: LimitKey, stored: dict[str, Any]) -> int:
    spec = LIMITS[key]
    value = stored.get(key)
    if type(value) is not int or value < spec.min_bytes:
        value = spec.default_bytes
    return min(value, upper_bound())


def read_limits() -> dict[LimitKey, int]:
    stored = _stored()
    return {key: _in_force(key, stored) for key in LIMITS}


def read_limit(key: LimitKey) -> int:
    """The limit in force. A missing or damaged setting means the default."""
    return _in_force(key, _stored())


def write_limit(key: LimitKey, value: int) -> None:
    """Store a new limit.

    Raises:
        ValueError: If ``value`` is outside the allowed range.
    """
    spec = LIMITS[key]
    if not spec.min_bytes <= value <= upper_bound():
        raise ValueError(f"The limit must be between {spec.min_bytes} and {upper_bound()} bytes")
    limits: dict[str, int] = {k: v for k, v in _stored().items() if k in LIMITS and type(v) is int}
    limits[key] = value
    limits = {k: v for k, v in limits.items() if v != LIMITS[k].default_bytes}
    path = resolve_data_dir() / FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(limits), encoding="utf-8")
    tmp.replace(path)


def _hint(key: LimitKey) -> str:
    return f'An administrator can change the limit "{LIMITS[key].label}" in Settings.'


async def read_upload_limited(file: UploadFile, key: LimitKey, *, what: str = "File") -> bytes:
    """Read an upload into memory, answering 413 past the administrator's limit for its kind."""
    return await read_upload_bounded(file, read_limit(key), what=what, hint=_hint(key))


async def read_body_limited(request: Request, key: LimitKey, *, what: str = "Upload") -> bytes:
    """The same for a raw request body."""
    return await read_body_bounded(request, read_limit(key), what=what, hint=_hint(key))
