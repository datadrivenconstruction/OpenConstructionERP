# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""One set of rules for files that arrive from outside: bidders, buyers, suppliers, field workers.

Whoever holds a link or a portal session is not a colleague, so every such
upload is checked the same way: an allow-list of extensions, a size limit, first
bytes that read as what the name says, and a cap on how many files may stand.
A module picks an :class:`UploadPolicy` and keeps its own rule for whose file it
is and when it is locked.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

from fastapi import HTTPException, status
from pydantic import BaseModel

from app.core.file_signature import ALLOWED_PHOTO_TYPES, SIGNATURE_BYTES_REQUIRED, detect, mime_for_signature
from app.core.i18n import t

if TYPE_CHECKING:
    from app.modules.documents.models import Document

MB: Final = 1024 * 1024

#: Upper bound for one file from outside.
MAX_FILE_BYTES: Final = 25 * MB
#: Files one outsider may keep on one record.
MAX_FILES: Final = 30

#: Extension -> (stored MIME, what the first bytes must read as; ``None`` for plain text).
_TYPES: Final[Mapping[str, tuple[str, str | None]]] = {
    ".pdf": ("application/pdf", "pdf"),
    ".doc": ("application/msword", "ole"),
    ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "zip"),
    ".xls": ("application/vnd.ms-excel", "ole"),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "zip"),
    ".csv": ("text/csv", None),
    ".txt": ("text/plain", None),
    ".zip": ("application/zip", "zip"),
    ".jpg": ("image/jpeg", "jpeg"),
    ".jpeg": ("image/jpeg", "jpeg"),
    ".png": ("image/png", "png"),
    ".gif": ("image/gif", "gif"),
    ".webp": ("image/webp", "webp"),
    ".heic": ("image/heic", "heic"),
    ".heif": ("image/heif", "heif"),
    ".tif": ("image/tiff", "tiff"),
    ".tiff": ("image/tiff", "tiff"),
    ".x84": ("application/xml", "xml"),
    ".xml": ("application/xml", "xml"),
    ".mp4": ("video/mp4", "video"),
    ".mov": ("video/quicktime", "video"),
}
_PHOTO_EXTENSIONS: Final = frozenset(ext for ext, (_, sig) in _TYPES.items() if sig in ALLOWED_PHOTO_TYPES)
#: Windows PE, ELF, Mach-O and script openers, refused whatever the name.
_EXECUTABLE_PREFIXES: Final = (
    b"MZ",
    b"\x7fELF",
    b"\xfe\xed\xfa",
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
    b"#!",
)
#: First box of an MP4 or QuickTime container; older QuickTime files open without ``ftyp``.
_VIDEO_BOXES: Final = frozenset({b"ftyp", b"moov", b"mdat", b"wide"})


@dataclass(frozen=True)
class UploadPolicy:
    """What one kind of outsider may send."""

    extensions: frozenset[str]
    max_bytes: int = MAX_FILE_BYTES
    max_files: int = MAX_FILES
    #: Extensions with a limit of their own, e.g. site video.
    max_bytes_for: Mapping[str, int] = field(default_factory=dict)
    #: Phones name a HEIC or PNG shot ``.jpg``: any photo passes under any photo extension.
    any_photo: bool = False

    def limits(self) -> UploadLimits:
        """The rules in the form the upload page shows them."""
        return UploadLimits(
            extensions=sorted(ext.lstrip(".") for ext in self.extensions),
            max_file_mb=self.max_bytes // MB,
            max_files=self.max_files,
        )


class UploadLimits(BaseModel):
    """Upload rules as the outsider reads them before choosing a file."""

    extensions: list[str]
    max_file_mb: int
    max_files: int


#: The bidder's rules, which other business partners share.
PARTNER_UPLOADS: Final = UploadPolicy(
    extensions=frozenset(
        {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".txt", ".zip", ".jpg", ".jpeg", ".png", ".x84", ".xml"}
    )
)


class UploadRefusedError(Exception):
    """A file or a removal was refused. ``code`` is stable; :meth:`http` words it for the reader."""

    def __init__(self, code: str, status_code: int, **params: object) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code
        self.params = params

    def http(self) -> HTTPException:
        """The refusal with a translated reason, as ``{"code", "message"}``."""
        return HTTPException(
            status_code=self.status_code,
            detail={"code": self.code, "message": t(_MESSAGE_KEYS[self.code], **self.params)},
        )


_MESSAGE_KEYS: Final[Mapping[str, str]] = {
    "empty_file": "api_errors.upload_empty",
    "file_too_large": "api_errors.attachment_too_large",
    "file_type_not_allowed": "api_errors.upload_type_not_allowed",
    "not_a_pdf": "api_errors.upload_type_not_allowed",
    "too_many_files": "api_errors.upload_too_many",
    "file_locked": "api_errors.upload_locked",
}


def type_refused(extensions: frozenset[str], code: str = "file_type_not_allowed") -> UploadRefusedError:
    """The refusal of a wrong type, naming the accepted ones."""
    allowed = ", ".join(sorted(ext.lstrip(".").upper() for ext in extensions))
    return UploadRefusedError(code, status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, allowed=allowed)


def too_large(max_bytes: int) -> UploadRefusedError:
    """The refusal of an oversize file, naming the limit in force."""
    return UploadRefusedError("file_too_large", status.HTTP_413_CONTENT_TOO_LARGE, max_mb=max_bytes // MB)


def extension_of(file_name: str) -> str:
    """The lower-case last extension of a client-supplied name, with its dot."""
    return Path(file_name or "").suffix.lower()


def check_file(policy: UploadPolicy, file_name: str, content: bytes) -> str:
    """The MIME type to store the file with.

    Raises:
        UploadRefusedError: The file is empty, too large, of a type the policy does
            not take, or its first bytes are not what the name says.
    """
    if not content:
        raise UploadRefusedError("empty_file", status.HTTP_422_UNPROCESSABLE_CONTENT)
    ext = extension_of(file_name)
    limit = policy.max_bytes_for.get(ext, policy.max_bytes)
    if len(content) > limit:
        raise too_large(limit)
    head = content[:SIGNATURE_BYTES_REQUIRED]
    if ext not in policy.extensions or head.startswith(_EXECUTABLE_PREFIXES):
        raise type_refused(policy.extensions)
    mime, expected = _TYPES[ext]
    detected = detect(head)
    if policy.any_photo and ext in _PHOTO_EXTENSIONS and detected in ALLOWED_PHOTO_TYPES:
        return mime_for_signature(detected)
    if expected == "video":
        matches = detected is None and head[4:8] in _VIDEO_BOXES
    else:
        matches = expected is None or detected == expected
    if not matches:
        raise type_refused(policy.extensions, "not_a_pdf" if ext == ".pdf" else "file_type_not_allowed")
    return mime


def check_room(policy: UploadPolicy, standing: int, *, replacing: int = 0) -> None:
    """Refuse one more file when ``standing`` files, less the replaced ones, already fill the cap."""
    if standing - replacing >= policy.max_files:
        raise UploadRefusedError("too_many_files", status.HTTP_409_CONFLICT, max_files=policy.max_files)


def locked() -> UploadRefusedError:
    """The refusal to take out a file somebody already relies on."""
    return UploadRefusedError("file_locked", status.HTTP_409_CONFLICT)


def staff_touched(document: Document) -> bool:
    """Whether the receiving side has already moved the filed document on, so it is no longer the sender's to remove."""
    state = (document.cde_state or "wip").lower()
    return state != "wip" or (document.version or 1) > 1 or document.parent_document_id is not None
