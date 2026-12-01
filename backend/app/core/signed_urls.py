# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Signed, expiring file links: token format and the file resolver registry.

A link names a file as ``(kind, id)`` (the same pair ``file_references`` uses), never a
path, so the download endpoint re-resolves the file and re-checks containment on every
call. The token is ``v1.<kid>.<body>.<sig>``:

* ``body`` is base64url JSON: kind, id, expiry, disposition, audience, the per-file
  nonce current at signing time, and a ``jti`` when the link is one-time.
* ``sig`` is HMAC-SHA256 under a purpose-bound subkey of the JWT key ring. The subkey
  differs from the one upload tokens use, so a download token never verifies as an
  upload token or a session token. ``kid`` names the ring entry, so rotating
  ``JWT_SECRET`` (old secret kept in ``JWT_PREVIOUS_SECRETS``) keeps issued links valid.

No client IP is bound: a link opened on a phone after being mailed from a laptop works.
Revocation is per file: rotating the file's nonce kills every link minted before it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

TOKEN_VERSION = "v1"
_SUBKEY_DOMAIN = b"oe-signed-file-link:v1"
DEFAULT_TTL_SECONDS = 900
MAX_TTL_SECONDS = 7 * 24 * 3600

Disposition = Literal["attachment", "inline"]
DISPOSITIONS: frozenset[str] = frozenset({"attachment", "inline"})
# Who a link was minted for; the endpoint refuses an audience it does not know.
AUDIENCES: frozenset[str] = frozenset({"share_link", "guest", "digest", "export", "internal"})


@dataclass(frozen=True)
class FileRef:
    """A file named the way ``file_references`` names it."""

    kind: str
    id: str


@dataclass(frozen=True)
class ResolvedFile:
    """Where the bytes of a file live; exactly one of ``local_path`` / ``storage_key`` is set."""

    filename: str
    media_type: str
    local_path: Path | None = None
    storage_key: str | None = None
    project_id: str | None = None


@dataclass(frozen=True)
class LinkClaims:
    """The verified content of a token."""

    kind: str
    id: str
    expires_at: int
    disposition: str
    audience: str
    nonce: str
    jti: str | None
    kid: str


Resolver = Callable[[Any, str], Awaitable[ResolvedFile | None]]
_resolvers: dict[str, Resolver] = {}


def register_file_resolver(kind: str, resolver: Resolver) -> None:
    """Register how files of ``kind`` are located (idempotent; the last registration wins)."""
    _resolvers[kind] = resolver


def get_file_resolver(kind: str) -> Resolver | None:
    """Return the resolver for ``kind`` or None."""
    return _resolvers.get(kind)


def registered_kinds() -> frozenset[str]:
    """Kinds a link may currently name."""
    return frozenset(_resolvers)


def _ring() -> list[tuple[str, bytes]]:
    from app.config import get_settings
    from app.core.jwt_keys import verification_keys

    return [
        (kid, hmac.new(s.encode("utf-8"), _SUBKEY_DOMAIN, hashlib.sha256).digest())
        for kid, s in verification_keys(get_settings())
    ]


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sig(key: bytes, kid: str, body: str) -> str:
    return _b64(hmac.new(key, f"{TOKEN_VERSION}.{kid}.{body}".encode("ascii"), hashlib.sha256).digest())


def clamp_ttl(expires_in: int | None) -> int:
    """Bound a requested lifetime to ``[1, MAX_TTL_SECONDS]``; None means the default."""
    if expires_in is None:
        return DEFAULT_TTL_SECONDS
    return max(1, min(int(expires_in), MAX_TTL_SECONDS))


def sign_token(
    file: FileRef,
    *,
    nonce: str,
    expires_in: int | None = None,
    disposition: str = "attachment",
    audience: str = "internal",
    one_time: bool = False,
    now: float | None = None,
) -> tuple[str, LinkClaims]:
    """Mint a token for ``file``; pure, the caller supplies the file's current nonce."""
    if disposition not in DISPOSITIONS:
        raise ValueError(f"disposition must be one of {sorted(DISPOSITIONS)}")
    if audience not in AUDIENCES:
        raise ValueError(f"audience must be one of {sorted(AUDIENCES)}")
    issued = time.time() if now is None else now
    claims = LinkClaims(
        kind=file.kind,
        id=str(file.id),
        expires_at=int(issued) + clamp_ttl(expires_in),
        disposition=disposition,
        audience=audience,
        nonce=nonce,
        jti=secrets.token_urlsafe(16) if one_time else None,
        kid="",
    )
    body = _b64(
        json.dumps(
            {
                "k": claims.kind,
                "i": claims.id,
                "e": claims.expires_at,
                "d": claims.disposition,
                "a": claims.audience,
                "n": claims.nonce,
                "j": claims.jti,
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    )
    kid, key = _ring()[0]
    token = f"{TOKEN_VERSION}.{kid}.{body}.{_sig(key, kid, body)}"
    return token, LinkClaims(**{**claims.__dict__, "kid": kid})


class InvalidLink(Exception):
    """The token is malformed, forged, signed with a retired key, or expired."""


def verify_token(token: str, *, now: float | None = None) -> LinkClaims:
    """Check format, signature and expiry; nonce and one-time use are the caller's job."""
    parts = (token or "").split(".")
    if len(parts) != 4 or parts[0] != TOKEN_VERSION or len(token) > 2048:
        raise InvalidLink("malformed")
    _, kid, body, sig = parts
    key = next((k for ring_kid, k in _ring() if ring_kid == kid), None)
    if key is None or not hmac.compare_digest(sig, _sig(key, kid, body)):
        raise InvalidLink("signature")
    try:
        data = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError) as exc:
        raise InvalidLink("malformed") from exc
    if not isinstance(data, dict):
        raise InvalidLink("malformed")
    expires_at = data.get("e")
    if not isinstance(expires_at, int) or expires_at < (time.time() if now is None else now):
        raise InvalidLink("expired")
    if data.get("d") not in DISPOSITIONS or data.get("a") not in AUDIENCES:
        raise InvalidLink("malformed")
    return LinkClaims(
        kind=str(data.get("k") or ""),
        id=str(data.get("i") or ""),
        expires_at=expires_at,
        disposition=data["d"],
        audience=data["a"],
        nonce=str(data.get("n") or ""),
        jti=data.get("j") or None,
        kid=kid,
    )


def content_disposition(disposition: str, filename: str) -> str:
    """RFC 6266 header value with an ASCII fallback and a UTF-8 ``filename*``."""
    from urllib.parse import quote

    safe = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in filename) or "download"
    return f"{disposition}; filename=\"{safe}\"; filename*=UTF-8''{quote(filename, safe='')}"
