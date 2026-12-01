# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""360 panorama detection and memory-bounded image handling.

A spherical site capture is stored as one equirectangular image: twice as wide
as it is tall, often tagged in its XMP packet with ``ProjectionType`` (the
photo-sphere ``GPano`` vocabulary). Detection reads the image header and the
head of the file only; nothing here decodes the full pixel buffer.

Panoramas are larger than ordinary photos (a 16384x8192 sphere is 128 MP), so
the upload path allows them a higher pixel cap than ``MAX_PHOTO_PIXELS``. That
is only safe because every decode of such an image goes through JPEG draft
mode, which lets the decoder produce a 1/2, 1/4 or 1/8 scale image directly,
and because the EXIF GPS block is removed by rewriting one JPEG segment instead
of re-encoding the picture.
"""

from __future__ import annotations

import io
import logging
import re
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: Width over height of a full equirectangular sphere.
EQUIRECT_RATIO = 2.0
#: Relative tolerance on the 2:1 ratio (stitchers round to even pixel counts).
RATIO_TOLERANCE = 0.01
#: Ratio-only detection needs at least this width; a 2:1 phone crop is not a sphere.
MIN_RATIO_DETECT_WIDTH = 3000
#: Below this width a sphere looks blurred on a desktop screen (validation warns).
MIN_PANORAMA_WIDTH = 4096
#: Pixel ceiling for a panorama, twice the ordinary photo cap: 16384 x 8192.
#: It equals Pillow's hard bomb limit for the pinned 64 MP ``MAX_IMAGE_PIXELS``,
#: so the header read still opens such a file (with a warning, never an error).
MAX_PANORAMA_PIXELS = 128 * 1024 * 1024
#: Long side of the preview the viewer textures the sphere with. 4096 px is the
#: texture size every mobile GPU accepts.
PREVIEW_MAX_SIDE = 4096
PREVIEW_QUALITY = 85
#: XMP sits in the first APP segments; scanning more than this is wasted work.
XMP_SCAN_BYTES = 1024 * 1024

PROJECTIONS: tuple[str, ...] = ("equirectangular", "cylindrical", "cubemap")

_EXIF_GPS_IFD_TAG = 0x8825
_JPEG_SOI = b"\xff\xd8"
_EXIF_HEADER = b"Exif\x00\x00"

# Attribute form ``ProjectionType="equirectangular"`` and element form
# ``<ProjectionType>equirectangular</ProjectionType>``, any namespace prefix.
_XMP_ATTR = r'(?:\w+:)?{name}\s*=\s*["\']([^"\']*)["\']'
_XMP_ELEM = r"<(?:\w+:)?{name}>\s*([^<]*?)\s*</(?:\w+:)?{name}>"


@dataclass(frozen=True)
class PanoramaInfo:
    """What the header and XMP packet say about one image."""

    is_panorama: bool
    projection: str | None = None
    source: str | None = None  # "xmp" | "ratio"
    width: int | None = None
    height: int | None = None
    pose_heading_deg: float | None = None
    image_format: str | None = None

    def as_meta(self) -> dict[str, Any]:
        """The JSON stored under ``metadata.panorama`` on the photo row."""
        return {
            "source": self.source,
            "projection": self.projection,
            "pose_heading_deg": self.pose_heading_deg,
        }


def _xmp_value(text: str, name: str) -> str | None:
    for pattern in (_XMP_ATTR, _XMP_ELEM):
        match = re.search(pattern.format(name=name), text)
        if match:
            return match.group(1).strip()
    return None


def read_xmp_panorama(head: bytes) -> dict[str, Any]:
    """Panorama fields of the XMP packet found in ``head`` (empty when there is none)."""
    start = head.find(b"<x:xmpmeta")
    if start < 0:
        start = head.find(b"ProjectionType")
        if start < 0:
            return {}
        start = max(0, start - 4096)
    end = head.find(b"</x:xmpmeta>", start)
    packet = head[start : end if end > 0 else start + 65536]
    text = packet.decode("utf-8", errors="ignore")
    out: dict[str, Any] = {}
    projection = _xmp_value(text, "ProjectionType")
    if projection:
        out["projection"] = projection.lower()
    heading = _xmp_value(text, "PoseHeadingDegrees")
    if heading is not None:
        try:
            value = float(heading)
            if -360.0 <= value <= 360.0:
                out["pose_heading_deg"] = value % 360.0
        except ValueError:
            pass
    return out


def is_two_to_one(width: int | None, height: int | None) -> bool:
    """True when ``width`` is twice ``height`` within :data:`RATIO_TOLERANCE`."""
    if not width or not height or width <= 0 or height <= 0:
        return False
    return abs(width / height - EQUIRECT_RATIO) <= EQUIRECT_RATIO * RATIO_TOLERANCE


def classify(
    width: int | None, height: int | None, xmp: dict[str, Any], image_format: str | None = None
) -> PanoramaInfo:
    """Decide from size and XMP fields alone (pure, unit-tested)."""
    projection = xmp.get("projection")
    heading = xmp.get("pose_heading_deg")
    if projection in PROJECTIONS:
        return PanoramaInfo(True, projection, "xmp", width, height, heading, image_format)
    if is_two_to_one(width, height) and (width or 0) >= MIN_RATIO_DETECT_WIDTH:
        return PanoramaInfo(True, "equirectangular", "ratio", width, height, heading, image_format)
    return PanoramaInfo(False, None, None, width, height, heading, image_format)


def header_size(content: bytes) -> tuple[int | None, int | None, str | None]:
    """``(width, height, format)`` from the header, without decoding pixels."""
    try:
        from PIL import Image
    except Exception:  # noqa: BLE001 - no Pillow: size unknown
        return None, None, None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(content)) as img:
                return int(img.width), int(img.height), img.format
    except Exception:  # noqa: BLE001 - unreadable header: size unknown
        return None, None, None


def detect(content: bytes) -> PanoramaInfo:
    """Detect a panorama from the header and the XMP packet of ``content``."""
    width, height, fmt = header_size(content)
    return classify(width, height, read_xmp_panorama(content[:XMP_SCAN_BYTES]), fmt)


def allowed_pixels(info: PanoramaInfo, ordinary_cap: int) -> int:
    """Pixel cap for this image: the panorama cap only for a JPEG panorama.

    Draft-mode decoding exists for JPEG only, so any other format keeps the
    ordinary cap even when it is a panorama.
    """
    if info.is_panorama and (info.image_format or "").upper() == "JPEG":
        return max(ordinary_cap, MAX_PANORAMA_PIXELS)
    return ordinary_cap


def open_reduced(content: bytes, target: tuple[int, int]) -> Any:
    """Open ``content`` and, for JPEG, ask the decoder for a reduced scale.

    The returned image is still lazy; ``load()``, ``thumbnail()`` or
    ``convert()`` decode it at the reduced size. The caller closes it.
    """
    from PIL import Image

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        img = Image.open(io.BytesIO(content))
    if img.format == "JPEG":
        img.draft(None, target)
    return img


def render_preview(content: bytes, max_side: int = PREVIEW_MAX_SIDE) -> bytes | None:
    """A JPEG preview no larger than ``max_side`` on its long edge, or ``None``. Best effort."""
    try:
        from PIL import Image

        img = open_reduced(content, (max_side, max_side // 2))
        try:
            img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=PREVIEW_QUALITY, optimize=True, progressive=True)
        finally:
            img.close()
        return out.getvalue()
    except Exception:  # noqa: BLE001 - the original stays viewable without a preview
        logger.warning("panorama preview failed", exc_info=True)
        return None


def write_preview(content: bytes, dest: Path, max_side: int = PREVIEW_MAX_SIDE) -> bool:
    """Write :func:`render_preview` to ``dest``; ``False`` when no preview could be made."""
    data = render_preview(content, max_side)
    if data is None:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return True


def _jpeg_segments(content: bytes) -> list[tuple[int, int, int]] | None:
    """``(marker, start, end)`` of every segment before the scan data, or ``None``."""
    if not content.startswith(_JPEG_SOI):
        return None
    out: list[tuple[int, int, int]] = []
    pos = 2
    size = len(content)
    while pos + 4 <= size:
        if content[pos] != 0xFF:
            return None
        marker = content[pos + 1]
        if marker == 0xFF:  # fill byte
            pos += 1
            continue
        if marker == 0xDA:  # start of scan: everything after is image data
            return out
        if 0xD0 <= marker <= 0xD9 or marker == 0x01:
            pos += 2
            continue
        length = int.from_bytes(content[pos + 2 : pos + 4], "big")
        if length < 2 or pos + 2 + length > size:
            return None
        out.append((marker, pos, pos + 2 + length))
        pos += 2 + length
    return None


def strip_jpeg_exif_gps(content: bytes) -> bytes | None:
    """Remove the EXIF GPS block from a JPEG without re-encoding the picture.

    Only the ``Exif`` APP1 segment is rewritten; XMP and every other segment and
    the compressed image data are copied byte for byte. When that segment cannot
    be rebuilt, it is dropped whole, so GPS never survives. Returns ``None`` for
    a file that is not a parseable JPEG (the caller keeps its own path), and the
    input unchanged when there is no GPS block.
    """
    segments = _jpeg_segments(content)
    if segments is None:
        return None
    for marker, start, end in segments:
        payload = content[start + 4 : end]
        if marker != 0xE1 or not payload.startswith(_EXIF_HEADER):
            continue
        replacement = b""
        try:
            from PIL import Image

            exif = Image.Exif()
            exif.load(payload)
            if _EXIF_GPS_IFD_TAG not in exif:
                return content
            del exif[_EXIF_GPS_IFD_TAG]
            rebuilt = exif.tobytes()
            if not rebuilt.startswith(_EXIF_HEADER):
                rebuilt = _EXIF_HEADER + rebuilt
            if len(rebuilt) + 2 <= 0xFFFF:
                replacement = b"\xff\xe1" + (len(rebuilt) + 2).to_bytes(2, "big") + rebuilt
        except Exception:  # noqa: BLE001 - unreadable EXIF: drop the whole segment
            replacement = b""
        return content[:start] + replacement + content[end:]
    return content
