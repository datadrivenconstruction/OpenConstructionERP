# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Vision-model reading of a sheet scale, one more signal for ``decide_scale``.

Runs only when the cheaper text, dimension and scale-bar signals left the page
undecided and an AI provider is configured. The model sees the whole page at a
low resolution with the title block enlarged below it and must answer a strict
JSON object; anything outside that contract is dropped. Its readings join the
decision as ``ai_vision`` signals with a capped confidence, so a vision answer
alone never reaches the one-click prefill threshold and is never applied.

Geometry: ``PdfPage.words()`` and ``drawings()`` are in unrotated top-left page
space while the rendered image (and so every model bbox) is in displayed space.
:func:`to_display` maps the former into the latter so both can be compared.
"""

from __future__ import annotations

import base64
import io
import json
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app.modules.takeoff.scale_detect import ScaleSignal, _ratio_is_plausible

KIND = "ai_vision"
# A vision answer is a hint: kept below the 0.85 single-signal prefill bar.
MAX_CONFIDENCE = 0.7
FULL_PAGE_MAX_PX = 1400
# Image plus prompt and a short JSON answer, for the cost-cap preflight.
PREFLIGHT_TOKENS = 3000
TITLE_BLOCK_FRACTION = 0.35  # right / bottom share of the sheet that holds the title block

SYSTEM = "You read the drawing scale of one construction sheet. Reply with one JSON object only, no prose."

PROMPT = """The image shows a whole drawing sheet on top and its title block corner enlarged below it.
Return exactly this JSON object:
{
  "scale_text": string or null,       // the printed scale note as written, e.g. "1/8\\" = 1'-0\\"" or "1:100"
  "ratio": number or null,            // N of 1:N for that note (1/8" = 1'-0" is 96, 1" = 20' is 240)
  "unit_system": "metric" | "imperial" | null,
  "nts": boolean,                     // true when the sheet says NOT TO SCALE / NTS
  "scale_bar": boolean,               // true when a graphic scale bar is drawn
  "confidence": number,               // 0..1, how sure you are of "ratio"
  "details": [                        // one entry per detail or view that prints its own scale
    {"label": string, "scale_text": string, "ratio": number,
     "bbox": [x0, y0, x1, y1]}        // fractions 0..1 of the TOP sheet image, origin top-left
  ]
}
Use null rather than guessing. Do not convert a scale you cannot read."""

CallFn = Callable[[str, str, str | None], Awaitable[tuple[str, int]]]


@dataclass
class VisionDetail:
    label: str
    scale_text: str
    ratio: float
    bbox: tuple[float, float, float, float]
    region: str


@dataclass
class VisionReading:
    scale_text: str | None = None
    ratio: float | None = None
    unit_system: str | None = None
    nts: bool = False
    scale_bar: bool = False
    confidence: float = 0.0
    details: list[VisionDetail] = field(default_factory=list)


def to_display(x: float, y: float, width: float, height: float, rotation: int) -> tuple[float, float]:
    """Unrotated top-left page point -> displayed page point.

    ``width`` / ``height`` are the UNROTATED page size; rotation is clockwise as
    in the PDF /Rotate key.
    """
    r = rotation % 360
    if r == 90:
        return height - y, x
    if r == 180:
        return width - x, height - y
    if r == 270:
        return y, width - x
    return x, y


def box_to_display(
    box: tuple[float, float, float, float], width: float, height: float, rotation: int
) -> tuple[float, float, float, float]:
    """Axis-aligned box in unrotated space -> the same box in displayed space."""
    a = to_display(box[0], box[1], width, height, rotation)
    b = to_display(box[2], box[3], width, height, rotation)
    return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) else None


def _ratio(v: Any) -> float | None:
    f = _num(v)
    return f if f is not None and f >= 1 and _ratio_is_plausible(round(f)) else None


def _bbox(v: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(v, list) or len(v) != 4:
        return None
    nums = [_num(x) for x in v]
    if any(n is None or n < 0 or n > 1 for n in nums):
        return None
    x0, y0, x1, y1 = (float(n) for n in nums)  # type: ignore[arg-type]
    if x1 <= x0 or y1 <= y0:
        return None
    return x0, y0, x1, y1


def parse_reply(data: Any) -> VisionReading | None:
    """Validate the model's object against the contract; ``None`` when it breaks it."""
    if not isinstance(data, dict):
        return None
    conf = _num(data.get("confidence"))
    unit = data.get("unit_system")
    text = data.get("scale_text")
    reading = VisionReading(
        scale_text=text.strip()[:80] if isinstance(text, str) and text.strip() else None,
        ratio=_ratio(data.get("ratio")),
        unit_system=unit if unit in ("metric", "imperial") else None,
        nts=data.get("nts") is True,
        scale_bar=data.get("scale_bar") is True,
        confidence=max(0.0, min(1.0, conf)) if conf is not None else 0.0,
    )
    raw_details = data.get("details")
    for i, d in enumerate(raw_details if isinstance(raw_details, list) else []):
        if not isinstance(d, dict):
            continue
        ratio, bbox = _ratio(d.get("ratio")), _bbox(d.get("bbox"))
        if ratio is None or bbox is None:
            continue
        label = d.get("label") if isinstance(d.get("label"), str) else ""
        st = d.get("scale_text") if isinstance(d.get("scale_text"), str) else ""
        reading.details.append(VisionDetail(label[:60], st[:80], ratio, bbox, f"ai_detail_{i + 1}"))
    return reading


def reading_from_dict(data: dict[str, Any]) -> VisionReading:
    """Rebuild a cached reading (already validated when it was stored)."""
    details = [
        VisionDetail(d["label"], d["scale_text"], float(d["ratio"]), tuple(d["bbox"]), d["region"])  # type: ignore[arg-type]
        for d in data.get("details") or []
    ]
    return VisionReading(
        scale_text=data.get("scale_text"),
        ratio=data.get("ratio"),
        unit_system=data.get("unit_system"),
        nts=bool(data.get("nts")),
        scale_bar=bool(data.get("scale_bar")),
        confidence=float(data.get("confidence") or 0.0),
        details=details,
    )


def signals_from_reading(reading: VisionReading, page: int) -> list[ScaleSignal]:
    """Readings -> ``ai_vision`` signals; each detail keeps its own region."""
    conf = min(reading.confidence, MAX_CONFIDENCE)
    out: list[ScaleSignal] = []
    if reading.details:
        for d in reading.details:
            ev = f"AI: {d.label} {d.scale_text}".strip()
            out.append(ScaleSignal(KIND, d.ratio, conf, page, ev, d.region))
    elif reading.ratio is not None:
        out.append(ScaleSignal(KIND, reading.ratio, conf, page, f"AI: {reading.scale_text or ''}".strip()))
    return out


def page_image_b64(pg: Any) -> str:
    """Whole page at low resolution with the title block corner enlarged under it."""
    from PIL import Image

    r = pg.rect
    full_dpi = 72.0 * FULL_PAGE_MAX_PX / max(r.width, r.height, 1.0)
    full = pg.render(dpi=full_dpi)
    clip = (r.width * (1 - TITLE_BLOCK_FRACTION), r.height * (1 - TITLE_BLOCK_FRACTION), r.width, r.height)
    tb = pg.render(dpi=full_dpi * 2, clip=clip)
    top = Image.frombytes("RGB", (full.width, full.height), full.samples)
    bottom = Image.frombytes("RGB", (tb.width, tb.height), tb.samples)
    canvas = Image.new("RGB", (max(top.width, bottom.width), top.height + bottom.height), "white")
    canvas.paste(top, (0, 0))
    canvas.paste(bottom, (0, top.height))
    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


async def read_page_scale(image_b64: str, call: CallFn, page: int) -> tuple[VisionReading | None, list[ScaleSignal]]:
    """Ask the model once; a broken reply or a provider error gives no signals."""
    from app.modules.ai.ai_client import extract_json

    try:
        raw, _tokens = await call(SYSTEM, PROMPT, image_b64)
    except Exception:  # noqa: BLE001 - the vision signal is optional, the text decision stands
        return None, []
    try:
        data = extract_json(raw) if isinstance(raw, str) else raw
    except (ValueError, json.JSONDecodeError):
        return None, []
    reading = parse_reply(data)
    if reading is None:
        return None, []
    return reading, signals_from_reading(reading, page)


def make_call(resolved: Any) -> CallFn:
    """Bind the resolved provider to ``call_ai`` (same pattern as the AI takeoff pipeline)."""
    from app.modules.ai.ai_client import call_ai

    async def _fn(system: str, prompt: str, image_b64: str | None) -> tuple[str, int]:
        return await call_ai(
            system=system,
            prompt=prompt,
            image_base64=image_b64,
            image_media_type="image/png",
            max_tokens=800,
            **resolved.call_kwargs(),
        )

    return _fn
