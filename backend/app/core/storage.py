# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Storage backend abstraction for binary blobs.

Used by BIM geometry files, CAD uploads, takeoff PDFs, and generated
reports - anything that today lives under ``data/`` on the local
filesystem should eventually flow through this abstraction so operators
can point OpenConstructionERP at an S3-compatible bucket instead.

Two implementations ship in-tree:

- :class:`LocalStorageBackend` - writes to the local filesystem under a
  base directory.  This is the default and preserves the existing
  v1.3.x on-disk layout byte-for-byte.
- :class:`S3StorageBackend` - writes to an S3-compatible bucket via
  ``aioboto3``.  ``aioboto3`` is declared as an optional dependency
  (``pip install openconstructionerp[s3]``); importing the class
  without it raises a clear :class:`ImportError` only when the user
  actually tries to instantiate it.

Keys
----
Storage keys are forward-slash POSIX-style paths such as
``bim/{project_id}/{model_id}/geometry.dae``.  They never start with a
leading ``/`` and never contain backslashes - the :class:`LocalStorageBackend`
translates them into native paths when touching the filesystem.

Factory
-------
:func:`get_storage_backend` reads the :class:`~app.config.Settings`
singleton and returns the backend configured by the
``STORAGE_BACKEND`` environment variable (``local`` or ``s3``).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import shutil
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.config import Settings

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────────────
# Multipart upload data classes (RFC 34 §4 W0.5)
# ──────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class MultipartSession:
    """Handle to an in-progress multipart upload.

    For S3 backends ``upload_id`` is the value returned by
    ``CreateMultipartUpload``; for the local backend it's a UUID4 used as
    the directory name under ``<base>/.multipart/``.

    The session is *resumable*: callers may serialise the dataclass
    (e.g. into Redis or a job row) and reconstruct it later to upload
    further parts or to call :meth:`complete_multipart`.
    """

    upload_id: str
    key: str
    backend: str  # "local" or "s3"
    started_at: datetime
    metadata: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class PartInfo:
    """Result of uploading a single part of a multipart upload.

    ``part_number`` is 1-based to match the S3 multipart API.  ``etag``
    is whatever the backend returns for the part - for S3 it's the MD5
    hex (quoted), for the local backend it's the SHA-256 hex of the
    chunk.
    """

    part_number: int  # 1-based
    etag: str
    size_bytes: int


@dataclass(frozen=True)
class StorageObject:
    """Result of finalising a multipart upload (or any other write that
    wants to expose canonical metadata to the caller).
    """

    key: str
    size_bytes: int
    etag: str
    sha256: str | None = None


@dataclass(frozen=True)
class PresignedUrl:
    """Short-lived URL that lets a caller PUT (or GET) an object directly.

    For the local backend the URL is a same-origin route (handled by a
    FastAPI endpoint that the coordinator must wire up - see the TODO in
    :meth:`LocalStorageBackend.presigned_put_url`).  For S3 it is a true
    presigned URL signed with SigV4.
    """

    url: str
    method: str  # "PUT" usually
    expires_at: datetime
    headers: dict[str, str] = field(default_factory=dict)


# ── HMAC token helpers (used by LocalStorageBackend.presigned_put_url) ──


def _local_upload_token_secrets() -> list[bytes]:
    """Resolve the secrets for local upload tokens, signing secret first.

    Pulled from the JWT key ring so it rotates with the rest of the auth
    surface: tokens are signed with the current ``JWT_SECRET`` and accepted
    under any secret still listed in ``JWT_PREVIOUS_SECRETS``. Falls back to
    a process-local secret if settings are unavailable (e.g. during
    tooling).  The fallback is *not* stable across restarts, which is fine -
    local presigned URLs are intended to live for at most an hour.
    """
    try:
        from app.config import get_settings
        from app.core.jwt_keys import ring_secrets

        ring = ring_secrets(get_settings())
    except Exception:  # pragma: no cover - settings unavailable in tooling
        ring = []
    if ring:
        return [str(secret).encode("utf-8") for secret in ring]
    # Module-level fallback: cache one random secret for the life of the
    # process.  Distinct workers will reject each other's tokens, but a
    # single-process dev deployment is the only target for the local
    # backend anyway.
    global _LOCAL_FALLBACK_SECRET
    try:
        return [_LOCAL_FALLBACK_SECRET]
    except NameError:
        pass
    _LOCAL_FALLBACK_SECRET = secrets.token_bytes(32)
    return [_LOCAL_FALLBACK_SECRET]


def _sign_local_upload_token(payload: dict[str, object]) -> str:
    """Encode ``payload`` as a compact HMAC-signed token.

    Format: ``<base64-json>.<hex-hmac-sha256>`` - small, opaque, no
    external dep on PyJWT.  The router endpoint that consumes the token
    must call :func:`_verify_local_upload_token` to unpack it.
    """
    import base64

    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    body_b64 = base64.urlsafe_b64encode(body).rstrip(b"=").decode("ascii")
    sig = hmac.new(_local_upload_token_secrets()[0], body_b64.encode("ascii"), hashlib.sha256)
    return f"{body_b64}.{sig.hexdigest()}"


def _verify_local_upload_token(token: str) -> dict[str, object] | None:
    """Decode and verify a token produced by :func:`_sign_local_upload_token`.

    Returns the payload dict on success, ``None`` on signature mismatch
    or expiry.  The caller (the not-yet-wired router endpoint) is
    responsible for matching ``key`` against the URL path.
    """
    import base64

    try:
        body_b64, sig_hex = token.split(".", 1)
    except ValueError:
        return None
    if not any(
        hmac.compare_digest(sig_hex, hmac.new(secret, body_b64.encode("ascii"), hashlib.sha256).hexdigest())
        for secret in _local_upload_token_secrets()
    ):
        return None
    try:
        padded = body_b64 + "=" * (-len(body_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, json.JSONDecodeError):
        return None
    expires_at = payload.get("expires_at")
    if isinstance(expires_at, (int, float)) and expires_at < time.time():
        return None
    return payload  # type: ignore[no-any-return]


# ──────────────────────────────────────────────────────────────────────────
# Key normalisation
# ──────────────────────────────────────────────────────────────────────────


def _normalise_key(key: str) -> str:
    """Validate and normalise a storage key.

    Raises ``ValueError`` for keys that are absolute, contain ``..``
    segments, or use backslashes.  The result is a POSIX path with no
    leading slash.
    """
    if not isinstance(key, str) or not key:
        raise ValueError("Storage key must be a non-empty string")
    if "\\" in key:
        raise ValueError(f"Storage key must not contain backslashes: {key!r}")
    if key.startswith("/"):
        raise ValueError(f"Storage key must be relative (no leading '/'): {key!r}")
    parts = [p for p in key.split("/") if p]
    if any(p == ".." for p in parts):
        raise ValueError(f"Storage key must not contain '..' segments: {key!r}")
    return "/".join(parts)


# ──────────────────────────────────────────────────────────────────────────
# Abstract base
# ──────────────────────────────────────────────────────────────────────────


class StorageBackend(ABC):
    """Abstract storage backend for binary blobs.

    All methods are async.  Implementations SHOULD not leak the
    underlying backend type into caller code - use :func:`url_for` to
    decide whether to redirect or stream, not ``isinstance`` checks.
    """

    @abstractmethod
    async def put(self, key: str, content: bytes) -> None:
        """Write ``content`` to ``key``, overwriting any existing blob."""

    async def put_stream(self, key: str, src_path: Path) -> None:
        """Persist the file at ``src_path`` to ``key`` without loading it
        into memory.

        The default implementation reads ``src_path`` fully and delegates
        to :meth:`put`.  Subclasses should override with a true streaming
        implementation when one is available - see
        :class:`LocalStorageBackend.put_stream` (uses ``shutil.move`` /
        ``copyfileobj``) and :class:`S3StorageBackend.put_stream`
        (uses ``upload_fileobj`` for multipart).

        The source file is NOT removed by this method - the caller owns
        the temp-file lifecycle.
        """

        def _read() -> bytes:
            return src_path.read_bytes()

        content = await asyncio.to_thread(_read)
        await self.put(key, content)

    @abstractmethod
    async def get(self, key: str) -> bytes:
        """Read the blob at ``key`` and return its bytes.

        Raises :class:`FileNotFoundError` if ``key`` does not exist.
        """

    @abstractmethod
    async def exists(self, key: str) -> bool:
        """Return ``True`` if a blob is stored under ``key``."""

    @abstractmethod
    async def delete(self, key: str) -> None:
        """Delete the blob at ``key``.

        A missing key is *not* an error - implementations should no-op
        in that case (matches ``rm -f`` semantics).
        """

    @abstractmethod
    async def delete_prefix(self, prefix: str) -> int:
        """Delete every blob whose key starts with ``prefix``.

        Returns the number of blobs removed.
        """

    @abstractmethod
    async def size(self, key: str) -> int:
        """Return the size of the blob at ``key`` in bytes.

        Raises :class:`FileNotFoundError` if ``key`` does not exist.
        """

    async def list_prefix(
        self,
        prefix: str,
        *,
        include_backcompat_roots: bool = False,
    ) -> list[tuple[str, int]]:
        """Return ``(key, size_bytes)`` for every blob under ``prefix``.

        This is a **bulk** probe: one round-trip to the storage backend
        regardless of how many objects sit under ``prefix``.  It's the
        right primitive when a caller would otherwise issue N parallel
        ``exists()`` / ``size()`` calls - e.g. list endpoints that need
        to summarise per-row storage usage across a paginated set.

        ``include_backcompat_roots`` is a read-only, opt-in flag honoured by
        backends that own multiple data roots (the local filesystem backend):
        when ``True`` the same prefix is ALSO listed under every other
        platform-owned data root in :func:`safe_data_roots`, de-duplicated by
        key (active root wins). This mirrors how
        :meth:`LocalStorageBackend._existing_path_for` rescues an exact-case
        ``exists()`` probe across back-compat roots, so a bulk listing covers
        the same blobs a single ``exists()`` would have found. Backends with a
        single namespace (S3) ignore the flag.

        The default implementation raises :class:`NotImplementedError`.
        :class:`LocalStorageBackend` walks the directory tree once;
        :class:`S3StorageBackend` paginates ``list_objects_v2`` until
        truncation completes.  Returned keys are full storage keys
        (POSIX path) - callers slice them by the model_id segment when
        grouping results.
        """
        _ = (prefix, include_backcompat_roots)
        raise NotImplementedError(
            f"{type(self).__name__} does not implement list_prefix(). "
            "Callers must fall back to per-object exists()/size() probes."
        )

    async def read_bytes(self, key: str) -> bytes:
        """Return the blob at ``key`` as a single ``bytes`` object.

        Default implementation delegates to :meth:`get`.  Subclasses
        that prefer a ``read_bytes``-shaped API (e.g. simple wrappers
        around ``pathlib.Path.read_bytes``) may override this instead
        of :meth:`get`, in which case the default :meth:`open_stream`
        fallback below will still work - it calls :meth:`read_bytes`.

        Raises :class:`FileNotFoundError` if ``key`` does not exist.
        """
        return await self.get(key)

    async def open_stream(self, key: str) -> AsyncIterator[bytes]:
        """Return an async iterator yielding the blob in chunks.

        Concrete subclasses typically override this as an async
        generator (``async def`` + ``yield``) - see
        :class:`LocalStorageBackend` and :class:`S3StorageBackend`.

        When a subclass implements only :meth:`get` or :meth:`read_bytes`
        but not :meth:`open_stream`, this default reads the whole blob
        into memory and yields it as a single chunk.  That keeps the
        streaming endpoint functional for simple community backends at
        the cost of loading the blob in full - not ideal for large
        files.  A DEBUG line is emitted per call so authors can see
        when the fallback engaged and know to provide a real streaming
        implementation.

        If neither :meth:`read_bytes` (nor its underlying :meth:`get`)
        is overridden, :class:`NotImplementedError` is raised with a
        hint pointing to the two methods the subclass must provide.
        """
        try:
            payload = await self.read_bytes(key)
        except NotImplementedError as exc:
            raise NotImplementedError(
                "StorageBackend subclasses must override either "
                "open_stream() for streamed reads, or read_bytes()/get() "
                "so the default open_stream() fallback has something to "
                "yield. See LocalStorageBackend for an example of the "
                "streaming form."
            ) from exc
        logger.debug(
            "storage.open_stream default fallback engaged for backend=%s key=%r "
            "(%d bytes) - override open_stream() for true streaming",
            type(self).__name__,
            key,
            len(payload),
        )
        yield payload

    def url_for(self, key: str, *, expires_in: int = 3600, content_disposition: str | None = None) -> str | None:
        """Return a presigned download URL for ``key``.

        The local backend returns ``None`` - callers then fall back to
        serving the blob through their own route via :meth:`open_stream`.
        The S3 backend returns a short-lived presigned ``GET`` URL which
        callers can ``RedirectResponse`` to; ``content_disposition`` becomes the
        ``Content-Disposition`` the bucket answers with.
        """
        _ = (key, expires_in, content_disposition)
        return None

    def local_path(self, key: str) -> Path | None:
        """Return the on-disk path for ``key`` when the blob lives on a local
        filesystem, else ``None``.

        This is the local-disk counterpart to :meth:`url_for`: where
        ``url_for`` lets an S3-backed caller redirect the browser to a
        presigned URL, ``local_path`` lets a filesystem-backed caller hand the
        path to something like ``FileResponse`` and stream straight from disk
        with HTTP Range support and no in-memory copy.  Prefer this over an
        ``isinstance`` check so callers stay backend-agnostic.

        The default returns ``None`` so remote backends (S3) and any community
        backend without an on-disk representation transparently fall back to
        the caller's byte path (:meth:`get` / :meth:`open_stream`).  Only
        :class:`LocalStorageBackend` overrides this.
        """
        _ = key
        return None

    # -- Multipart upload (RFC 34 §4 W0.5) ------------------------------
    #
    # These four methods are intentionally *concrete* (not @abstractmethod)
    # so that simple community backends defined before the W0.5 surface
    # existed continue to instantiate.  Backends that don't support
    # multipart uploads will surface a NotImplementedError only when a
    # caller actually invokes one of these methods, not at construction
    # time.  Real implementations live on LocalStorageBackend and
    # S3StorageBackend below.

    async def initiate_multipart(
        self,
        key: str,
        content_type: str | None = None,
    ) -> MultipartSession:
        """Begin a multipart upload for ``key``.

        Returns a :class:`MultipartSession` whose ``upload_id`` callers
        may persist and use to resume the upload from a different
        process or worker.  Backends that don't support multipart raise
        :class:`NotImplementedError`.
        """
        _ = (key, content_type)
        raise NotImplementedError(f"{type(self).__name__} does not support multipart uploads")

    async def upload_part(
        self,
        session: MultipartSession,
        part_number: int,
        data: bytes,
    ) -> PartInfo:
        """Upload one chunk of a multipart upload.

        ``part_number`` is 1-based.  S3 requires every part except the
        last to be at least 5 MiB; this is the caller's responsibility -
        the backend does not enforce it because tests and small uploads
        legitimately use shorter parts.
        """
        _ = (session, part_number, data)
        raise NotImplementedError(f"{type(self).__name__} does not support multipart uploads")

    async def complete_multipart(
        self,
        session: MultipartSession,
        parts: list[PartInfo],
    ) -> StorageObject:
        """Finalise a multipart upload.

        Concatenates the previously-uploaded parts in ``part_number``
        order, atomically renames the result into the canonical ``key``
        location, and cleans up the staging area.  If
        ``session.metadata`` contains a ``sha256`` hex string, the
        completed object's SHA-256 MUST match - otherwise the staging
        area is left in place and :class:`ValueError` is raised so the
        caller can retry.
        """
        _ = (session, parts)
        raise NotImplementedError(f"{type(self).__name__} does not support multipart uploads")

    async def abort_multipart(self, session: MultipartSession) -> None:
        """Cancel a multipart upload and release any staged parts."""
        _ = session
        raise NotImplementedError(f"{type(self).__name__} does not support multipart uploads")

    async def presigned_put_url(
        self,
        key: str,
        content_type: str | None = None,
        expires_seconds: int = 3600,
    ) -> PresignedUrl:
        """Return a short-lived URL the caller can ``PUT`` directly to.

        The default implementation refuses - backends that support
        direct browser uploads MUST override.  See
        :class:`LocalStorageBackend` and :class:`S3StorageBackend` for
        the two shipped implementations.
        """
        _ = (key, content_type, expires_seconds)
        raise NotImplementedError(f"{type(self).__name__} does not support presigned PUT URLs")

    async def presigned_upload_part_url(
        self,
        session: MultipartSession,
        part_number: int,
        expires_seconds: int = 3600,
    ) -> PresignedUrl:
        """Return a short-lived URL the caller can ``PUT`` one multipart part to.

        This is the presigned-direct path for very large uploads (5-200 GB
        reality-capture scans): the server opens a multipart upload via
        :meth:`initiate_multipart`, mints one of these URLs per part, and the
        browser / CLI ``PUT``\\ s each part straight to object storage without
        the FastAPI core ever touching the bytes.  ``part_number`` is 1-based to
        match the S3 multipart API.

        The default implementation refuses - backends that support direct
        browser uploads MUST override.  See :class:`LocalStorageBackend` and
        :class:`S3StorageBackend` for the two shipped implementations.
        """
        _ = (session, part_number, expires_seconds)
        raise NotImplementedError(f"{type(self).__name__} does not support presigned multipart part URLs")


# ──────────────────────────────────────────────────────────────────────────
# Local filesystem implementation
# ──────────────────────────────────────────────────────────────────────────


class LocalStorageBackend(StorageBackend):
    """Filesystem-backed storage under ``base_dir``.

    Every key is resolved to ``base_dir / key`` with parent directories
    created on demand.  I/O happens on a thread to keep the event loop
    responsive; this matches the v1.3.x behaviour without pulling in
    ``aiofiles``.
    """

    _STREAM_CHUNK_SIZE: int = 1024 * 1024  # 1 MiB

    def __init__(self, base_dir: Path) -> None:
        self.base_dir: Path = Path(base_dir).resolve()

    # -- helpers --------------------------------------------------------

    def _path_for(self, key: str) -> Path:
        """Map ``key`` onto the concrete filesystem path."""
        normalised = _normalise_key(key)
        # Translate POSIX key into native parts.
        path = self.base_dir.joinpath(*normalised.split("/"))
        # Defence-in-depth: resolve and ensure containment.
        resolved = path.resolve()
        try:
            resolved.relative_to(self.base_dir)
        except ValueError as exc:
            raise ValueError(f"Storage key {key!r} escapes base_dir {self.base_dir}") from exc
        return resolved

    def _existing_path_for(self, key: str) -> Path | None:
        """Resolve ``key`` to an existing file, with a read-only back-compat fallback.

        The active ``base_dir`` is tried first. If the blob is not there we
        probe every OTHER platform-owned data root (see :func:`safe_data_roots`)
        for the same key. This is what lets a model whose geometry was written
        under a DIFFERENT data-dir resolution - e.g. before ``OE_DATA_DIR`` was
        honoured here, or under the package-relative default that a later
        ``pip install -U`` replaced - still be served instead of 404'ing.

        Reads fall back; WRITES never do (``put``/``delete``/``cleanup`` stay on
        ``base_dir``). Containment is re-checked against each candidate root with
        ``relative_to`` so a crafted key can never escape a data root. Returns
        ``None`` when the blob exists nowhere.
        """
        primary = self._path_for(key)  # raises ValueError on key escape
        if primary.is_file():
            return primary
        parts = _normalise_key(key).split("/")
        for base in safe_data_roots():
            base = base.resolve()
            if base == self.base_dir:
                continue
            try:
                candidate = base.joinpath(*parts).resolve()
                candidate.relative_to(base)
            except (OSError, ValueError):
                continue
            if candidate.is_file():
                logger.info(
                    "storage: key %r absent under active base %s; served from back-compat data root %s",
                    key,
                    self.base_dir,
                    base,
                )
                return candidate
        return None

    # -- public API -----------------------------------------------------

    async def put(self, key: str, content: bytes) -> None:
        path = self._path_for(key)

        def _write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

        await asyncio.to_thread(_write)

    async def put_stream(self, key: str, src_path: Path) -> None:
        """Move/copy ``src_path`` to ``key`` without loading it into memory.

        Uses ``shutil.move`` when source and destination share a device
        (atomic rename, near-free for multi-GB files), falling back to
        ``shutil.copyfile`` (chunked under the hood) on cross-device
        moves.  The source file is consumed - callers must not assume it
        still exists after this returns.
        """
        path = self._path_for(key)

        def _move() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.move(str(src_path), str(path))
            except OSError:
                # Cross-device or permission edge case - fall back to a
                # plain copy and best-effort cleanup of the source.
                shutil.copyfile(str(src_path), str(path))
                try:
                    src_path.unlink()
                except OSError:
                    pass

        await asyncio.to_thread(_move)

    async def get(self, key: str) -> bytes:
        def _read() -> bytes:
            path = self._existing_path_for(key)
            if path is None:
                raise FileNotFoundError(f"No blob at key: {key}")
            return path.read_bytes()

        return await asyncio.to_thread(_read)

    async def exists(self, key: str) -> bool:
        return await asyncio.to_thread(lambda: self._existing_path_for(key) is not None)

    async def delete(self, key: str) -> None:
        path = self._path_for(key)

        def _remove() -> None:
            if path.is_file():
                path.unlink()
            elif path.is_dir():
                # Treat a directory key as a prefix sweep.
                shutil.rmtree(path, ignore_errors=True)

        await asyncio.to_thread(_remove)

    async def delete_prefix(self, prefix: str) -> int:
        normalised = _normalise_key(prefix) if prefix else ""
        root = self.base_dir if not normalised else self.base_dir.joinpath(*normalised.split("/"))

        def _sweep() -> int:
            if not root.exists():
                return 0
            count = 0
            if root.is_file():
                root.unlink()
                return 1
            for child in root.rglob("*"):
                if child.is_file():
                    count += 1
            shutil.rmtree(root, ignore_errors=True)
            return count

        return await asyncio.to_thread(_sweep)

    async def size(self, key: str) -> int:
        def _size() -> int:
            path = self._existing_path_for(key)
            if path is None:
                raise FileNotFoundError(f"No blob at key: {key}")
            return path.stat().st_size

        return await asyncio.to_thread(_size)

    async def list_prefix(
        self,
        prefix: str,
        *,
        include_backcompat_roots: bool = False,
    ) -> list[tuple[str, int]]:
        """Walk the directory tree under ``prefix`` once and return every
        ``(key, size_bytes)`` pair.

        Replaces N parallel ``exists()`` + ``size()`` probes with one
        ``rglob`` sweep - important for the BIM list endpoint where a
        50-row page would otherwise issue 150+ individual file stats.

        When ``include_backcompat_roots`` is True the same prefix is ALSO
        walked under every OTHER platform-owned data root (see
        :func:`safe_data_roots`), read-only, de-duplicated by key with the
        active ``base_dir`` winning. This makes a bulk listing cover the same
        blobs a single :meth:`_existing_path_for` (and therefore
        :meth:`exists`) probe already rescues - e.g. an uppercase
        ``geometry.GLB`` stranded under a pre-8.6.1 default root - so the BIM
        case-insensitive geometry fallback and size/summary scans never
        under-report. Containment is re-checked against each candidate root so
        a crafted key can never escape a data root.
        """
        normalised = _normalise_key(prefix) if prefix else ""
        key_parts = normalised.split("/") if normalised else []

        def _walk_root(base: Path) -> list[tuple[str, int]]:
            base = base.resolve()
            root = base if not key_parts else base.joinpath(*key_parts)
            try:
                root.relative_to(base)
            except ValueError:
                return []
            if not root.is_dir():
                return []
            out: list[tuple[str, int]] = []
            for child in root.rglob("*"):
                if not child.is_file():
                    continue
                try:
                    size_bytes = child.stat().st_size
                except OSError:
                    continue
                try:
                    rel = child.resolve().relative_to(base)
                except ValueError:
                    continue
                out.append((rel.as_posix(), size_bytes))
            return out

        def _walk() -> list[tuple[str, int]]:
            # Active base first so its keys win the de-dup below.
            seen: dict[str, int] = {}
            for key, size_bytes in _walk_root(self.base_dir):
                seen.setdefault(key, size_bytes)
            if include_backcompat_roots:
                for base in safe_data_roots():
                    if base.resolve() == self.base_dir:
                        continue
                    for key, size_bytes in _walk_root(base):
                        seen.setdefault(key, size_bytes)
            return list(seen.items())

        return await asyncio.to_thread(_walk)

    async def open_stream(self, key: str) -> AsyncIterator[bytes]:
        def _open() -> object:
            path = self._existing_path_for(key)
            if path is None:
                raise FileNotFoundError(f"No blob at key: {key}")
            return path.open("rb")

        handle = await asyncio.to_thread(_open)
        try:
            while True:
                chunk = await asyncio.to_thread(handle.read, self._STREAM_CHUNK_SIZE)  # type: ignore[attr-defined]
                if not chunk:
                    break
                yield chunk
        finally:
            await asyncio.to_thread(handle.close)  # type: ignore[attr-defined]

    def url_for(self, key: str, *, expires_in: int = 3600, content_disposition: str | None = None) -> str | None:
        # Local backend cannot presign - caller must stream through the route.
        return None

    def local_path(self, key: str) -> Path | None:
        """Resolve ``key`` to an existing on-disk file, honouring the same
        back-compat data roots as :meth:`get` / :meth:`exists`.

        Returns ``None`` when the blob exists under no data root, or when the
        key is structurally invalid, so callers can fall back cleanly without
        catching.  The returned path is guaranteed to sit inside a
        platform-owned data root because :meth:`_existing_path_for` re-checks
        containment with ``relative_to``.
        """
        try:
            return self._existing_path_for(key)
        except ValueError:
            return None

    # -- Multipart upload ------------------------------------------------

    _MULTIPART_DIR_NAME: str = ".multipart"
    _MULTIPART_META_FILE: str = "meta.json"

    def _multipart_root(self) -> Path:
        return self.base_dir / self._MULTIPART_DIR_NAME

    def _multipart_dir(self, upload_id: str) -> Path:
        # Defensive: upload_id is server-generated UUID4 in the happy
        # path, but resumed sessions may pass an attacker-controlled id.
        # Validate that it's a plain hex/uuid string with no separators.
        if not upload_id or any(c in upload_id for c in "/\\."):
            raise ValueError(f"Invalid multipart upload_id: {upload_id!r}")
        return self._multipart_root() / upload_id

    def _part_path(self, upload_id: str, part_number: int) -> Path:
        if part_number < 1:
            raise ValueError(f"part_number must be >= 1, got {part_number}")
        # Zero-pad so a directory listing sorts naturally.
        return self._multipart_dir(upload_id) / f"part-{part_number:05d}"

    async def initiate_multipart(
        self,
        key: str,
        content_type: str | None = None,
    ) -> MultipartSession:
        # Validate key now so callers fail fast before staging anything.
        _normalise_key(key)
        upload_id = uuid.uuid4().hex
        started_at = datetime.now(UTC)
        meta: dict[str, str] = {}
        if content_type:
            meta["content_type"] = content_type

        def _stage() -> None:
            staging = self._multipart_dir(upload_id)
            staging.mkdir(parents=True, exist_ok=True)
            meta_payload = {
                "upload_id": upload_id,
                "key": key,
                "started_at": started_at.isoformat(),
                "metadata": meta,
            }
            (staging / self._MULTIPART_META_FILE).write_text(
                json.dumps(meta_payload),
                encoding="utf-8",
            )

        await asyncio.to_thread(_stage)
        return MultipartSession(
            upload_id=upload_id,
            key=key,
            backend="local",
            started_at=started_at,
            metadata=meta,
        )

    async def upload_part(
        self,
        session: MultipartSession,
        part_number: int,
        data: bytes,
    ) -> PartInfo:
        if session.backend != "local":
            raise ValueError(f"Cannot upload local part for session backed by {session.backend!r}")
        path = self._part_path(session.upload_id, part_number)
        # SHA-256 of the chunk doubles as etag and lets the resumed
        # session detect duplicate uploads.
        digest = hashlib.sha256(data).hexdigest()

        def _write() -> int:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Write to a temp neighbour and rename, so a crashed write
            # never half-fills part-N.
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(path)
            return path.stat().st_size

        size_bytes = await asyncio.to_thread(_write)
        return PartInfo(part_number=part_number, etag=digest, size_bytes=size_bytes)

    async def complete_multipart(
        self,
        session: MultipartSession,
        parts: list[PartInfo],
    ) -> StorageObject:
        if session.backend != "local":
            raise ValueError(f"Cannot complete local upload for session backed by {session.backend!r}")
        if not parts:
            raise ValueError("complete_multipart requires at least one part")
        # Sort by part_number so callers can pass parts out-of-order
        # (e.g. concurrently uploaded parts collected via gather).
        ordered = sorted(parts, key=lambda p: p.part_number)
        # Verify the sequence is contiguous starting at 1 - S3 enforces
        # the same constraint; the local backend matches it for parity.
        expected_numbers = list(range(1, len(ordered) + 1))
        if [p.part_number for p in ordered] != expected_numbers:
            raise ValueError(
                f"Multipart parts must be contiguous starting at 1, got {[p.part_number for p in ordered]}"
            )

        staging = self._multipart_dir(session.upload_id)
        target = self._path_for(session.key)
        expected_sha = session.metadata.get("sha256")

        def _assemble() -> tuple[int, str, str]:
            if not staging.is_dir():
                raise FileNotFoundError(
                    f"Multipart staging area for upload_id={session.upload_id!r} "
                    f"is missing - did abort_multipart already run?"
                )
            # Streaming concat into a temp file under the target's parent
            # so the final rename is atomic and on the same filesystem.
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(target.suffix + f".multipart-{session.upload_id}.tmp")
            sha = hashlib.sha256()
            md5 = hashlib.md5(usedforsecurity=False)  # noqa: S324  (etag only)
            total = 0
            chunk_size = 1024 * 1024
            with tmp.open("wb") as out:
                for part in ordered:
                    part_path = self._part_path(session.upload_id, part.part_number)
                    if not part_path.is_file():
                        raise FileNotFoundError(f"Missing part {part.part_number} for upload {session.upload_id!r}")
                    with part_path.open("rb") as part_in:
                        while True:
                            buf = part_in.read(chunk_size)
                            if not buf:
                                break
                            sha.update(buf)
                            md5.update(buf)
                            out.write(buf)
                            total += len(buf)
            sha_hex = sha.hexdigest()
            md5_hex = md5.hexdigest()
            if expected_sha and expected_sha.lower() != sha_hex.lower():
                # Leave staging in place so the caller can retry.
                tmp.unlink(missing_ok=True)
                raise ValueError(
                    f"SHA-256 mismatch for multipart upload {session.upload_id!r}: "
                    f"expected={expected_sha} actual={sha_hex}"
                )
            tmp.replace(target)
            shutil.rmtree(staging, ignore_errors=True)
            return total, md5_hex, sha_hex

        total, md5_hex, sha_hex = await asyncio.to_thread(_assemble)
        return StorageObject(
            key=_normalise_key(session.key),
            size_bytes=total,
            etag=md5_hex,
            sha256=sha_hex,
        )

    async def abort_multipart(self, session: MultipartSession) -> None:
        if session.backend != "local":
            raise ValueError(f"Cannot abort local upload for session backed by {session.backend!r}")
        staging = self._multipart_dir(session.upload_id)

        def _remove() -> None:
            if staging.is_dir():
                shutil.rmtree(staging, ignore_errors=True)

        await asyncio.to_thread(_remove)

    async def presigned_put_url(
        self,
        key: str,
        content_type: str | None = None,
        expires_seconds: int = 3600,
    ) -> PresignedUrl:
        """Return a same-origin URL with a signed token.

        The matching PUT endpoint lives at
        ``app.modules.uploads.router`` (mounted at
        ``/api/v1/uploads/local/{token}``) - it verifies the token via
        ``_verify_local_upload_token``, confirms the path's ``key``
        matches the token payload, and streams the request body into
        ``LocalStorageBackend.put`` (or ``upload_part`` when a multipart
        ``upload_id`` is present).
        """
        normalised = _normalise_key(key)
        expires_at = datetime.now(UTC) + timedelta(seconds=int(expires_seconds))
        payload = {
            "key": normalised,
            "expires_at": int(expires_at.timestamp()),
            "content_type": content_type or "",
        }
        token = _sign_local_upload_token(payload)
        # Same-origin path; the deployment's reverse proxy decides the host.
        url = f"/api/v1/uploads/local/{token}"
        headers: dict[str, str] = {}
        if content_type:
            headers["Content-Type"] = content_type
        return PresignedUrl(
            url=url,
            method="PUT",
            expires_at=expires_at,
            headers=headers,
        )

    async def presigned_upload_part_url(
        self,
        session: MultipartSession,
        part_number: int,
        expires_seconds: int = 3600,
    ) -> PresignedUrl:
        """Return a same-origin signed URL for one multipart part.

        The token carries ``upload_id`` and ``part_number`` so the matching
        PUT endpoint at ``/api/v1/uploads/local/{token}`` routes the body
        through :meth:`upload_part` for the staged session instead of writing
        the canonical key.  This keeps the local backend at full parity with
        the S3 presigned-part flow used for direct-to-MinIO uploads.
        """
        if session.backend != "local":
            raise ValueError(f"Cannot presign local part for session backed by {session.backend!r}")
        if part_number < 1:
            raise ValueError(f"part_number must be >= 1, got {part_number}")
        normalised = _normalise_key(session.key)
        expires_at = datetime.now(UTC) + timedelta(seconds=int(expires_seconds))
        payload = {
            "key": normalised,
            "expires_at": int(expires_at.timestamp()),
            "content_type": "",
            "upload_id": session.upload_id,
            "part_number": int(part_number),
        }
        token = _sign_local_upload_token(payload)
        return PresignedUrl(
            url=f"/api/v1/uploads/local/{token}",
            method="PUT",
            expires_at=expires_at,
            headers={},
        )


# ──────────────────────────────────────────────────────────────────────────
# S3 implementation (optional dependency: aioboto3)
# ──────────────────────────────────────────────────────────────────────────


class S3StorageBackend(StorageBackend):
    """S3-compatible storage backend.

    Works with AWS S3, MinIO, Backblaze B2, DigitalOcean Spaces, and any
    other S3-protocol service.  Requires the ``aioboto3`` optional
    dependency - install it via ``pip install openconstructionerp[s3]``.
    """

    _STREAM_CHUNK_SIZE: int = 1024 * 1024  # 1 MiB

    def __init__(
        self,
        *,
        endpoint: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        region: str,
    ) -> None:
        try:
            import aioboto3  # noqa: F401  (import-time check only)
        except ImportError as exc:  # pragma: no cover - exercised at runtime
            # aioboto3 is not in requirements-desktop.lock, so a bundle
            # configured for S3 reaches this with no pip to act on the advice.
            from app.core.self_upgrade import DESKTOP_NO_EXTRA, repair_hint  # noqa: PLC0415

            raise ImportError(
                "S3StorageBackend requires the 'aioboto3' package. "
                + repair_hint("Install it with: pip install 'openconstructionerp[s3]'", DESKTOP_NO_EXTRA)
            ) from exc

        self._endpoint: str = endpoint
        self._access_key: str = access_key
        self._secret_key: str = secret_key
        self._bucket: str = bucket
        self._region: str = region
        # Lazy - a session is cheap but we still cache one instance.
        self._session: object | None = None

    # -- helpers --------------------------------------------------------

    def _get_session(self) -> object:
        if self._session is None:
            import aioboto3  # local import keeps base install lean

            self._session = aioboto3.Session()
        return self._session

    def _client_ctx(self) -> object:
        session = self._get_session()
        return session.client(  # type: ignore[attr-defined]
            "s3",
            endpoint_url=self._endpoint or None,
            aws_access_key_id=self._access_key or None,
            aws_secret_access_key=self._secret_key or None,
            region_name=self._region or None,
        )

    # -- public API -----------------------------------------------------

    async def put(self, key: str, content: bytes) -> None:
        normalised = _normalise_key(key)
        async with self._client_ctx() as client:  # type: ignore[attr-defined]
            await client.put_object(Bucket=self._bucket, Key=normalised, Body=content)

    async def put_stream(self, key: str, src_path: Path) -> None:
        """Upload ``src_path`` to ``key`` via aioboto3's ``upload_fileobj``.

        ``upload_fileobj`` automatically falls back to multipart upload
        for large files, so peak memory is bounded by the multipart
        chunk size (default 8 MB) regardless of source size.
        """
        normalised = _normalise_key(key)

        # Open the source synchronously - aioboto3's upload_fileobj wants
        # a file-like, and the work happens off-loop inside the client.
        def _open() -> object:
            return src_path.open("rb")

        handle = await asyncio.to_thread(_open)
        try:
            async with self._client_ctx() as client:  # type: ignore[attr-defined]
                await client.upload_fileobj(handle, self._bucket, normalised)
        finally:
            await asyncio.to_thread(handle.close)  # type: ignore[attr-defined]

    async def get(self, key: str) -> bytes:
        normalised = _normalise_key(key)
        async with self._client_ctx() as client:  # type: ignore[attr-defined]
            try:
                resp = await client.get_object(Bucket=self._bucket, Key=normalised)
            except Exception as exc:
                if _is_not_found(exc):
                    raise FileNotFoundError(f"No blob at key: {key}") from exc
                raise
            async with resp["Body"] as body:
                return await body.read()  # type: ignore[no-any-return]

    async def exists(self, key: str) -> bool:
        normalised = _normalise_key(key)
        async with self._client_ctx() as client:  # type: ignore[attr-defined]
            try:
                await client.head_object(Bucket=self._bucket, Key=normalised)
                return True
            except Exception as exc:
                if _is_not_found(exc):
                    return False
                raise

    async def delete(self, key: str) -> None:
        normalised = _normalise_key(key)
        async with self._client_ctx() as client:  # type: ignore[attr-defined]
            await client.delete_object(Bucket=self._bucket, Key=normalised)

    async def delete_prefix(self, prefix: str) -> int:
        normalised = _normalise_key(prefix) if prefix else ""
        removed = 0
        async with self._client_ctx() as client:  # type: ignore[attr-defined]
            continuation: str | None = None
            while True:
                kwargs: dict[str, object] = {
                    "Bucket": self._bucket,
                    "Prefix": normalised,
                }
                if continuation:
                    kwargs["ContinuationToken"] = continuation
                resp = await client.list_objects_v2(**kwargs)
                contents = resp.get("Contents") or []
                if contents:
                    delete_payload = {
                        "Objects": [{"Key": obj["Key"]} for obj in contents],
                        "Quiet": True,
                    }
                    await client.delete_objects(
                        Bucket=self._bucket,
                        Delete=delete_payload,
                    )
                    removed += len(contents)
                if not resp.get("IsTruncated"):
                    break
                continuation = resp.get("NextContinuationToken")
        return removed

    async def size(self, key: str) -> int:
        normalised = _normalise_key(key)
        async with self._client_ctx() as client:  # type: ignore[attr-defined]
            try:
                resp = await client.head_object(Bucket=self._bucket, Key=normalised)
            except Exception as exc:
                if _is_not_found(exc):
                    raise FileNotFoundError(f"No blob at key: {key}") from exc
                raise
            return int(resp["ContentLength"])

    async def list_prefix(
        self,
        prefix: str,
        *,
        include_backcompat_roots: bool = False,
    ) -> list[tuple[str, int]]:
        """Paginated ``list_objects_v2`` sweep under ``prefix``.

        Returns every ``(key, size_bytes)`` pair the bucket exposes for
        the prefix in a single logical operation.  ``list_objects_v2``
        is cheap (one HTTP call per 1000 keys) compared to N ``head_object``
        probes, so the BIM list endpoint can sub a single sweep in for
        what was previously a fan-out of artifact-size + has-original +
        find-geometry HEAD requests per row.

        ``include_backcompat_roots`` is accepted for API parity with
        :class:`LocalStorageBackend` but ignored: an S3 bucket is a single
        flat namespace with no sibling "back-compat" roots to consult.
        """
        _ = include_backcompat_roots
        normalised = _normalise_key(prefix) if prefix else ""
        out: list[tuple[str, int]] = []
        async with self._client_ctx() as client:  # type: ignore[attr-defined]
            continuation: str | None = None
            while True:
                kwargs: dict[str, object] = {
                    "Bucket": self._bucket,
                    "Prefix": normalised,
                }
                if continuation:
                    kwargs["ContinuationToken"] = continuation
                resp = await client.list_objects_v2(**kwargs)
                for obj in resp.get("Contents") or []:
                    try:
                        key = str(obj["Key"])
                        size_bytes = int(obj["Size"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    out.append((key, size_bytes))
                if not resp.get("IsTruncated"):
                    break
                continuation = resp.get("NextContinuationToken")
        return out

    async def open_stream(self, key: str) -> AsyncIterator[bytes]:
        normalised = _normalise_key(key)
        async with self._client_ctx() as client:  # type: ignore[attr-defined]
            try:
                resp = await client.get_object(Bucket=self._bucket, Key=normalised)
            except Exception as exc:
                if _is_not_found(exc):
                    raise FileNotFoundError(f"No blob at key: {key}") from exc
                raise
            async with resp["Body"] as body:
                while True:
                    chunk = await body.read(self._STREAM_CHUNK_SIZE)
                    if not chunk:
                        break
                    yield chunk

    def url_for(self, key: str, *, expires_in: int = 3600, content_disposition: str | None = None) -> str | None:
        """Return a presigned download URL (synchronous - uses botocore).

        ``aioboto3`` presigning is sync-safe because it just signs
        strings; no network calls happen here.
        """
        normalised = _normalise_key(key)
        try:
            import boto3  # botocore comes in via aioboto3, but boto3 is the

            # canonical presigner.  It is pulled in as a dependency of
            # aioboto3 so this import is safe when S3StorageBackend is
            # instantiated.
            from botocore.config import Config
        except ImportError:  # pragma: no cover - aioboto3 pulls boto3 in
            return None

        cfg = Config(signature_version="s3v4", region_name=self._region or None)
        client = boto3.client(
            "s3",
            endpoint_url=self._endpoint or None,
            aws_access_key_id=self._access_key or None,
            aws_secret_access_key=self._secret_key or None,
            region_name=self._region or None,
            config=cfg,
        )
        params: dict[str, str] = {"Bucket": self._bucket, "Key": normalised}
        if content_disposition:
            params["ResponseContentDisposition"] = content_disposition
        return client.generate_presigned_url("get_object", Params=params, ExpiresIn=int(expires_in))

    # -- Multipart upload ------------------------------------------------

    async def initiate_multipart(
        self,
        key: str,
        content_type: str | None = None,
    ) -> MultipartSession:
        normalised = _normalise_key(key)
        kwargs: dict[str, object] = {"Bucket": self._bucket, "Key": normalised}
        if content_type:
            kwargs["ContentType"] = content_type
        async with self._client_ctx() as client:  # type: ignore[attr-defined]
            resp = await client.create_multipart_upload(**kwargs)
        meta: dict[str, str] = {}
        if content_type:
            meta["content_type"] = content_type
        return MultipartSession(
            upload_id=str(resp["UploadId"]),
            key=normalised,
            backend="s3",
            started_at=datetime.now(UTC),
            metadata=meta,
        )

    async def upload_part(
        self,
        session: MultipartSession,
        part_number: int,
        data: bytes,
    ) -> PartInfo:
        if session.backend != "s3":
            raise ValueError(f"Cannot upload S3 part for session backed by {session.backend!r}")
        if part_number < 1:
            raise ValueError(f"part_number must be >= 1, got {part_number}")
        async with self._client_ctx() as client:  # type: ignore[attr-defined]
            resp = await client.upload_part(
                Bucket=self._bucket,
                Key=session.key,
                UploadId=session.upload_id,
                PartNumber=part_number,
                Body=data,
            )
        return PartInfo(
            part_number=part_number,
            etag=str(resp["ETag"]).strip('"'),
            size_bytes=len(data),
        )

    async def complete_multipart(
        self,
        session: MultipartSession,
        parts: list[PartInfo],
    ) -> StorageObject:
        if session.backend != "s3":
            raise ValueError(f"Cannot complete S3 upload for session backed by {session.backend!r}")
        if not parts:
            raise ValueError("complete_multipart requires at least one part")
        ordered = sorted(parts, key=lambda p: p.part_number)
        multipart_payload = {
            "Parts": [{"ETag": f'"{p.etag.strip(chr(34))}"', "PartNumber": p.part_number} for p in ordered],
        }
        async with self._client_ctx() as client:  # type: ignore[attr-defined]
            resp = await client.complete_multipart_upload(
                Bucket=self._bucket,
                Key=session.key,
                UploadId=session.upload_id,
                MultipartUpload=multipart_payload,
            )
            head = await client.head_object(Bucket=self._bucket, Key=session.key)
        total = int(head["ContentLength"])
        etag = str(resp.get("ETag", head.get("ETag", ""))).strip('"')
        # SHA-256 verification: S3 doesn't return SHA-256 by default; if
        # the caller stashed an expected digest in session.metadata they
        # are responsible for verifying it via a follow-up GET.  We
        # return the ETag (an S3-side digest) as the canonical etag.
        return StorageObject(
            key=session.key,
            size_bytes=total,
            etag=etag,
            sha256=session.metadata.get("sha256"),
        )

    async def abort_multipart(self, session: MultipartSession) -> None:
        if session.backend != "s3":
            raise ValueError(f"Cannot abort S3 upload for session backed by {session.backend!r}")
        async with self._client_ctx() as client:  # type: ignore[attr-defined]
            await client.abort_multipart_upload(
                Bucket=self._bucket,
                Key=session.key,
                UploadId=session.upload_id,
            )

    async def presigned_put_url(
        self,
        key: str,
        content_type: str | None = None,
        expires_seconds: int = 3600,
    ) -> PresignedUrl:
        normalised = _normalise_key(key)
        expires_at = datetime.now(UTC) + timedelta(seconds=int(expires_seconds))
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:  # pragma: no cover - aioboto3 pulls boto3 in
            raise ImportError(
                "S3StorageBackend.presigned_put_url requires boto3 (installed transitively via aioboto3)"
            ) from exc

        cfg = Config(signature_version="s3v4", region_name=self._region or None)
        client = boto3.client(
            "s3",
            endpoint_url=self._endpoint or None,
            aws_access_key_id=self._access_key or None,
            aws_secret_access_key=self._secret_key or None,
            region_name=self._region or None,
            config=cfg,
        )
        params: dict[str, object] = {"Bucket": self._bucket, "Key": normalised}
        if content_type:
            params["ContentType"] = content_type
        url = client.generate_presigned_url(
            "put_object",
            Params=params,
            ExpiresIn=int(expires_seconds),
        )
        headers: dict[str, str] = {}
        if content_type:
            headers["Content-Type"] = content_type
        return PresignedUrl(
            url=str(url),
            method="PUT",
            expires_at=expires_at,
            headers=headers,
        )

    async def presigned_upload_part_url(
        self,
        session: MultipartSession,
        part_number: int,
        expires_seconds: int = 3600,
    ) -> PresignedUrl:
        """Presign a single ``UploadPart`` request (SigV4).

        The browser / CLI ``PUT``\\ s the part body straight to S3/MinIO with
        this URL; the bytes never transit the FastAPI core.  Signing is a
        pure-CPU string operation - no network call happens here.
        """
        if session.backend != "s3":
            raise ValueError(f"Cannot presign S3 part for session backed by {session.backend!r}")
        if part_number < 1:
            raise ValueError(f"part_number must be >= 1, got {part_number}")
        expires_at = datetime.now(UTC) + timedelta(seconds=int(expires_seconds))
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:  # pragma: no cover - aioboto3 pulls boto3 in
            raise ImportError(
                "S3StorageBackend.presigned_upload_part_url requires boto3 (installed transitively via aioboto3)"
            ) from exc

        cfg = Config(signature_version="s3v4", region_name=self._region or None)
        client = boto3.client(
            "s3",
            endpoint_url=self._endpoint or None,
            aws_access_key_id=self._access_key or None,
            aws_secret_access_key=self._secret_key or None,
            region_name=self._region or None,
            config=cfg,
        )
        url = client.generate_presigned_url(
            "upload_part",
            Params={
                "Bucket": self._bucket,
                "Key": session.key,
                "UploadId": session.upload_id,
                "PartNumber": int(part_number),
            },
            ExpiresIn=int(expires_seconds),
        )
        return PresignedUrl(
            url=str(url),
            method="PUT",
            expires_at=expires_at,
            headers={},
        )


def _is_not_found(exc: BaseException) -> bool:
    """Best-effort ``404``/``NoSuchKey`` detection for aioboto3 errors."""
    msg = str(exc)
    if "NoSuchKey" in msg or "Not Found" in msg or "404" in msg:
        return True
    resp = getattr(exc, "response", None)
    if isinstance(resp, dict):
        status_code = resp.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if status_code in (404, "404"):
            return True
        code = resp.get("Error", {}).get("Code")
        if code in ("404", "NoSuchKey", "NotFound"):
            return True
    return False


async def copy_stored_blob_to_path(backend: StorageBackend, key: str, dest: Path) -> int:
    """Copy a stored blob to ``dest`` without holding it in memory; return the byte count.

    A local backend copies file to file; any other backend is streamed chunk by
    chunk. Raises :class:`FileNotFoundError` when ``key`` does not exist.
    """
    local = backend.local_path(key)
    if local is not None and local.is_file():
        await asyncio.to_thread(shutil.copyfile, local, dest)
        return dest.stat().st_size
    written = 0
    with dest.open("wb") as fh:
        async for chunk in backend.open_stream(key):
            await asyncio.to_thread(fh.write, chunk)
            written += len(chunk)
    return written


# ──────────────────────────────────────────────────────────────────────────
# Factory
# ──────────────────────────────────────────────────────────────────────────


def resolve_data_dir() -> Path:
    """Canonical writable data directory - the single source of truth.

    Every blob WRITE lands under this directory, and the BIM hub, the clash
    cache and the orphan-cleanup scan all defer to it, so they can never
    disagree about where a model's files live.

    Precedence (highest first)::

        OE_DATA_DIR  >  DATA_DIR  >  OE_CLI_DATA_DIR  >  default

    where ``default`` is the package-relative ``<package>/data`` for a
    source/git checkout, but a PERSISTENT per-user ``~/.openestimate`` when the
    package is installed under ``site-packages`` (see below).

    ``OE_DATA_DIR`` is honoured FIRST so an operator who points the platform
    at a persistent disk via that variable actually gets blobs written there.

    Two failure modes this fixes, both surfacing as a model marked ``ready``
    whose geometry endpoint 404s with "marked ready but its 3D geometry file is
    no longer on the server":

    1. **Standalone wheel install** - when no env var is set, the old default
       was always ``<package>/data``. Inside ``site-packages`` that directory
       is EPHEMERAL: a later ``pip install -U`` replaces the package tree and
       the BIM blobs vanish, while the DB row still says ``ready``. We now
       default such installs to ``~/.openestimate`` (the same persistent dir
       the CLI/desktop already use) so geometry survives upgrades. A source or
       git checkout (e.g. the demo VPS, which runs from a working tree) keeps
       ``<repo>/data`` because that is genuinely persistent.
    2. **OE_DATA_DIR ignored** - this resolution previously ignored
       ``OE_DATA_DIR`` while the download allow-list (:func:`safe_data_roots`),
       the demo seeder and the CLI all honoured it, so a deployment that set it
       wrote/read inconsistently across restarts. The precedence here now
       matches the rest of the platform.

    Either way, the OTHER location stays a back-compat READ root via
    :func:`safe_data_roots`, so blobs written under any prior resolution are
    still served by :meth:`LocalStorageBackend._existing_path_for` and never
    silently lost.

    ``app/core/storage.py`` -> ``parents[3]`` == repo/package root.
    """
    override = os.environ.get("OE_DATA_DIR") or os.environ.get("DATA_DIR") or os.environ.get("OE_CLI_DATA_DIR")
    # Trim, and treat whitespace as unset, the way the other two resolvers of
    # these same variables already do. A compose file spells "not set" as an
    # empty value, and taking that literally would resolve the data root to a
    # directory named a space rather than falling back.
    if override and override.strip():
        return Path(override.strip())
    here = Path(__file__).resolve()
    lowered_parts = {part.lower() for part in here.parts}
    if {"site-packages", "dist-packages"} & lowered_parts:
        # Installed wheel: package dir is wiped on upgrade -> use a persistent
        # per-user location instead. Works identically on Windows, macOS, Linux
        # (``Path.home()`` is cross-platform).
        return Path.home() / ".openestimate"
    return here.parents[3] / "data"


def _default_local_base_dir() -> Path:
    """Backwards-compatible alias for :func:`resolve_data_dir`."""
    return resolve_data_dir()


#: Sub-directory of the data dir that per-module upload roots hang off. Holding
#: the segment in one place is what lets a module name only its own leaves, so
#: the layout ``uploads/<module>/<bucket>/`` survives without every module
#: re-spelling the top of it.
UPLOADS_SUBDIR = "uploads"


def module_data_dir(*parts: str) -> Path:
    """Return a module-owned directory anchored on the resolved data dir.

    For roots that do NOT belong under ``uploads/`` - a module that historically
    wrote to ``data/<module>/...`` keeps exactly that layout, because for a
    source checkout the resolved data dir IS ``<repo>/data``.

    Prefer :func:`module_uploads_dir` for anything that stores user-supplied
    files; this is the escape hatch for the roots that predate that convention.

    Args:
        *parts: Path segments below the data dir, outermost first.

    Returns:
        The absolute directory. Nothing is created - the caller decides when.
    """
    return resolve_data_dir().joinpath(*parts)


def module_uploads_dir(*parts: str) -> Path:
    """Return a module's upload root, anchored on the resolved data dir.

    This is the ONLY sanctioned way for a module to name a directory it writes
    user-supplied files into. A literal such as ``Path("uploads/rfi/attachments")``
    is not a directory choice at all - it resolves against whatever directory
    the process was started in, which differs per deployment and is sometimes
    not writable. On a per-machine Windows install the Start Menu shortcut
    starts the app inside Program Files, where an unelevated user cannot create
    a directory, so the first attachment upload raised ``PermissionError`` from
    ``mkdir`` and the route answered a bare 500. On a server the same defect is
    quieter: restart from a different directory and new files land where the
    old ones are not, with nothing reporting the split.

    Resolution runs per call, through :func:`resolve_data_dir`, so
    ``OE_DATA_DIR`` / ``DATA_DIR`` / ``OE_CLI_DATA_DIR`` are all honoured - the
    desktop CLI exports the last of those before anything under ``app`` is
    imported, so even a module-level constant built from this lands correctly.

    Args:
        *parts: Path segments below ``<data dir>/uploads``, outermost first.
            Pass the module's historical sub-path so an existing install keeps
            finding its files under the same names.

    Returns:
        The absolute directory. Nothing is created - the caller decides when.
    """
    return resolve_data_dir().joinpath(UPLOADS_SUBDIR, *parts)


def legacy_cwd_uploads_dir(*parts: str) -> Path:
    """Return the pre-fix working-directory-relative upload root. READ-ONLY.

    Before upload roots were anchored on the data dir, ten modules wrote to a
    bare ``uploads/...`` literal, so the files physically live beside whatever
    directory the process was started in - for the common ``make dev-backend``
    and VPS deployments, the repo root. Those files are NEVER moved; they stay
    readable because :func:`upload_read_roots` keeps this location as a
    fallback read root.

    Writes must always go to :func:`module_uploads_dir`. Using this for a write
    would recreate the defect it exists to survive.

    Args:
        *parts: Path segments below the legacy ``uploads`` directory.

    Returns:
        The relative path, unresolved - it means the same thing the old code
        meant, which is "relative to the current working directory".
    """
    return Path(UPLOADS_SUBDIR).joinpath(*parts)


def upload_read_roots(primary_root: Path | None = None) -> list[Path]:
    """Return every root a stored relative upload path may physically live under.

    Ordered active-first: the root every write goes to, then the legacy
    working-directory-relative tree that earlier releases wrote to. Duplicates
    are dropped, so a deployment whose working directory already is the data
    dir sees one root rather than two.

    Args:
        primary_root: The authoritative root to try first. Defaults to
            :func:`module_uploads_dir`. Callers that keep their own module-level
            base constant pass it here so the constant stays the single thing a
            test has to redirect.

    Returns:
        Resolved, existing-or-not directories, most authoritative first.
    """
    roots: list[Path] = []
    active = module_uploads_dir() if primary_root is None else primary_root
    for candidate in (active, legacy_cwd_uploads_dir()):
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved not in roots:
            roots.append(resolved)
    return roots


def contained_upload_candidates(relative_path: str | Path, primary_root: Path | None = None) -> list[Path]:
    """Resolve a stored relative upload path against every read root, safely.

    A stored path is server-derived, but resolve-then-``relative_to`` is cheap
    insurance against a poisoned row or a future code path that stores a
    client-influenced value. A candidate that escapes its own root is dropped
    rather than returned, so an EMPTY result means "this path is not
    addressable" - which callers translate to 403 - while a non-empty result
    that contains no existing file means "nothing written there yet", a 404.

    Args:
        relative_path: Path relative to an upload root, e.g.
            ``rfi/attachments/<name>``. An absolute path is rejected outright.
        primary_root: The authoritative root to try first, as for
            :func:`upload_read_roots`.

    Returns:
        Resolved candidate paths, active root first. May be empty.
    """
    candidate_path = Path(relative_path)
    if candidate_path.is_absolute():
        return []
    candidates: list[Path] = []
    for root in upload_read_roots(primary_root):
        try:
            resolved = (root / candidate_path).resolve()
            resolved.relative_to(root)
        except (OSError, ValueError):
            continue
        if resolved not in candidates:
            candidates.append(resolved)
    return candidates


def find_existing_upload(relative_path: str | Path, primary_root: Path | None = None) -> Path | None:
    """Return the first readable file for a stored relative upload path.

    The active root wins when a file exists under both, so a re-upload never
    keeps serving the stale legacy copy.

    Args:
        relative_path: Path relative to an upload root.
        primary_root: The authoritative root to try first, as for
            :func:`upload_read_roots`.

    Returns:
        The resolved file, or ``None`` when the path escapes its root or no
        root holds it.
    """
    for candidate in contained_upload_candidates(relative_path, primary_root):
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def resolve_within(base: Path, *parts: str) -> Path:
    """Join untrusted ``parts`` under ``base`` and prove the result stays inside it.

    Rejects absolute parts, drive-qualified parts (``C:x`` on Windows), NUL
    bytes and any ``..`` traversal or symlink that lands outside ``base``.

    Args:
        base: Trusted directory the result must stay within.
        *parts: Untrusted path segments, e.g. names taken from an archive.

    Returns:
        The resolved path, which is ``base`` itself or a descendant of it.

    Raises:
        ValueError: when any part is unsafe or the result escapes ``base``.
    """
    root = base.resolve()
    for part in parts:
        if not part or "\x00" in part or ":" in part or Path(part).is_absolute() or part.startswith(("/", "\\")):
            raise ValueError(f"unsafe path segment: {part!r}")
    candidate = root.joinpath(*parts).resolve()
    candidate.relative_to(root)
    return candidate


def safe_data_roots() -> list[Path]:
    """Return the set of directories the platform is allowed to serve files from.

    A single download route in one module frequently has to serve a blob that a
    different module wrote (a /files mirror document pointing at a takeoff PDF,
    a dwg upload, or a bim artifact). Those files live under sibling roots, not
    just the one module's own upload base, so a route that only whitelists its
    own base 404s perfectly valid files.

    The roots returned here are every place the platform itself writes blobs:

    * the active storage base dir (``OE_DATA_DIR`` / ``DATA_DIR`` /
      ``OE_CLI_DATA_DIR`` / repo ``data/``) - this is where dwg uploads and
      bim artifacts land,
    * the package-relative ``<package>/data`` historical default - ALWAYS
      included as a read-only back-compat root even when it is not the active
      dir, because pre-8.6.1 standalone deployments (and any process that did
      not set the env vars) physically wrote blobs there. Without this a model
      written under the old default and then read under a newly-honoured
      ``OE_DATA_DIR`` would 404,
    * both brand-namespace home dirs ``~/.openestimate`` and
      ``~/.openestimator`` - takeoff PDFs and document uploads land here,
    * any operator-supplied ``OE_DATA_DIR`` / ``DATA_DIR`` / ``OE_CLI_DATA_DIR``.

    Callers use :func:`is_within_safe_root` to gate a resolved path before
    streaming it. This never widens access beyond directories the platform
    owns; it does not accept arbitrary absolute paths.
    """
    roots: list[Path] = []

    def _add(candidate: Path | None) -> None:
        if candidate is None:
            return
        try:
            resolved = candidate.resolve()
        except OSError:
            return
        if resolved not in roots:
            roots.append(resolved)

    _add(_default_local_base_dir())
    # Historical package-relative default, always a back-compat READ root.
    _add(Path(__file__).resolve().parents[3] / "data")
    home = Path.home()
    _add(home / ".openestimate")
    _add(home / ".openestimator")
    for env_name in ("OE_DATA_DIR", "DATA_DIR", "OE_CLI_DATA_DIR"):
        value = os.environ.get(env_name)
        if value:
            _add(Path(value))
    return roots


def is_within_safe_root(path: Path, *, extra_roots: list[Path] | None = None) -> bool:
    """Return True iff ``path`` is contained in one of the safe data roots.

    ``path`` must already be resolved by the caller. Containment is checked
    with ``Path.relative_to`` (not ``str.startswith``) so a sibling directory
    whose name merely shares a prefix cannot pass, and symlink escapes are
    defeated because the caller resolves first. ``extra_roots`` lets a caller
    add its own already-resolved base (e.g. the documents upload base) without
    re-deriving the platform-wide set.
    """
    roots = list(safe_data_roots())
    if extra_roots:
        for root in extra_roots:
            if root not in roots:
                roots.append(root)
    for root in roots:
        try:
            path.relative_to(root)
        except ValueError:
            continue
        else:
            return True
    return False


#: Directories below a data root that every project shares and whose file names
#: the platform generates (drawing and takeoff uploads, demo placeholders,
#: punch-list photos, buyer KYC files). Any other project blob lives below a
#: directory named after its project.
SHARED_BLOB_DIRS: tuple[tuple[str, ...], ...] = (
    ("dwg_uploads",),
    ("takeoff_documents",),
    (UPLOADS_SUBDIR, "demo"),
    (UPLOADS_SUBDIR, "_shared"),
    (UPLOADS_SUBDIR, "punchlist", "photos"),
    (UPLOADS_SUBDIR, "property_dev", "portal", "kyc"),
)


def is_within_project_scope(path: Path, project_id: object, *, extra_roots: list[Path] | None = None) -> bool:
    """Return True iff the resolved ``path`` is a blob of ``project_id``.

    Stricter than :func:`is_within_safe_root`: the file must sit below a
    directory named after the project (``uploads/<project>/``,
    ``bim/<project>/``, ``uploads/<module>/<project>/``) or inside one of
    :data:`SHARED_BLOB_DIRS`. A file directly in a data root, or in another
    project's directory, is refused even though it is inside a platform root.

    Args:
        path: Already-resolved file path.
        project_id: The project the row that names ``path`` belongs to.
        extra_roots: Additional resolved roots, e.g. a module's upload base and its parent.

    Returns:
        Whether a route may serve ``path`` for that project.
    """
    own = str(project_id).lower()
    roots = list(safe_data_roots())
    for root in extra_roots or []:
        if root not in roots:
            roots.append(root)
    for root in roots:
        try:
            rel = path.relative_to(root)
        except ValueError:
            continue
        dirs = tuple(part.lower() for part in rel.parts[:-1])
        if own in dirs:
            return True
        if any(dirs[: len(shared)] == shared for shared in SHARED_BLOB_DIRS):
            return True
    return False


def project_stored_file(raw: str | Path | None, project_id: object, *, primary_root: Path | None = None) -> Path | None:
    """Return the existing file a row of ``project_id`` names, or ``None`` when it may not be touched.

    The one gate for code that reads, serves or deletes a file by a path kept in
    a row: a stored path is only as trustworthy as every route that ever wrote it.

    Args:
        raw: Stored path. A relative one is looked up under the upload roots and the data roots.
        project_id: The project the row belongs to.
        primary_root: The module's own upload root, as for :func:`upload_read_roots`.

    Returns:
        The resolved regular file inside the project's scope, else ``None``.
    """
    if not raw or "\x00" in str(raw):
        return None
    uploads = upload_read_roots(primary_root)
    extra = [*uploads, *(root.parent for root in uploads)]
    stored = Path(raw)
    candidates = [stored] if stored.is_absolute() else [root / stored for root in [*extra, *safe_data_roots()]]
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
            if is_within_project_scope(resolved, project_id, extra_roots=extra) and resolved.is_file():
                return resolved
        except (OSError, ValueError):
            continue
    return None


def is_project_storage_key(key: str | None, project_id: object) -> bool:
    """Return True iff ``key`` is a relative storage key below a directory named after ``project_id``."""
    if not key or "\x00" in key or ":" in key:
        return False
    text = key.replace("\\", "/")
    parts = text.split("/")
    if text.startswith("/") or ".." in parts:
        return False
    return str(project_id).lower() in (part.lower() for part in parts[:-1])


def build_storage_backend(settings: Settings) -> StorageBackend:
    """Build a backend from ``settings`` without consulting any cache.

    Exposed so tests can construct a backend against custom settings.
    """
    backend_name = (getattr(settings, "storage_backend", "local") or "local").lower()

    if backend_name == "local":
        return LocalStorageBackend(_default_local_base_dir())

    if backend_name == "s3":
        return S3StorageBackend(
            endpoint=settings.s3_endpoint,
            access_key=settings.s3_access_key,
            secret_key=settings.s3_secret_key,
            bucket=settings.s3_bucket,
            region=settings.s3_region,
        )

    raise ValueError(f"Unknown storage backend {backend_name!r}. Expected one of: 'local', 's3'.")


@lru_cache(maxsize=1)
def get_storage_backend() -> StorageBackend:
    """Return the singleton backend configured by application settings."""
    from app.config import get_settings

    return build_storage_backend(get_settings())


def reset_storage_backend_cache() -> None:
    """Clear the :func:`get_storage_backend` singleton.

    Used by tests that flip ``storage_backend`` between cases.
    """
    get_storage_backend.cache_clear()
