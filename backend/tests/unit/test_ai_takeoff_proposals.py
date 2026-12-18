# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""AI takeoff proposals: junk candidates are dropped before storage, rotated sheets line up."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.core import pdf_reader
from app.modules.takeoff import ai_benchmark as bench
from app.modules.takeoff import ai_candidate_filter as cf
from app.modules.takeoff import ai_pipeline as pipe
from app.modules.takeoff import ai_profiles as prof_mod
from app.modules.takeoff.ai_pipeline_service import AiPipelineService

GREEN = bench.GREEN
H = 595.0
W = 842.0


def _poly(pts: list[tuple[float, float]], fill: tuple[float, float, float]) -> str:
    body = [f"{fill[0]} {fill[1]} {fill[2]} rg 0 0 0 RG 0.5 w", f"{pts[0][0]} {H - pts[0][1]} m"]
    body += [f"{x} {H - y} l" for x, y in pts[1:]]
    return "\n".join([*body, "h B"])


def _text(x: float, y: float, s: str) -> str:
    return f"BT /F1 8 Tf 0 0 0 rg {x} {H - y} Td ({s}) Tj ET"


def _rect(x: float, y: float, w: float, h: float) -> list[tuple[float, float]]:
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def _junk_plan_pdf() -> bytes:
    """One real lawn, plus the shapes a vector sheet carries that are not takeoff items."""
    hatch = [(100 + i * 0.1, 450 + (i % 2) * 4) for i in range(2500)] + [(350, 480), (100, 480)]
    parts = [
        _poly(_rect(10, 10, 822, 575), GREEN),  # border frame
        _poly(_rect(40, 40, 300, 200), GREEN),  # the real region
        _poly(_rect(40, 40, 300, 200), GREEN),  # the same path painted twice
        _poly(_rect(400, 300, 50, 12), GREEN),  # box around a word
        _text(402, 309, "Residence"),
        _poly(_rect(500, 300, 25, 25), GREEN),  # a tick mark, 0.14 m2 at 1:43
        _poly(hatch, GREEN),  # hatch outline
        _poly(_rect(660, 60, 14, 14), GREEN),  # legend swatch
        _text(680, 71, "Lawn"),
        _text(40, H - 8, "SCALE 1:100"),
    ]
    return bench._page_pdf(W, H, "\n".join(parts))


def _page(pdf: bytes, *, displayed: bool = True) -> dict[str, Any]:
    doc = pdf_reader.open_pdf(pdf)
    try:
        pg = doc[0]
        return {
            "drawings": pg.drawings(displayed=displayed),
            "words": pg.words(displayed=displayed),
            "page_w": float(pg.rect.width),
            "page_h": float(pg.rect.height),
        }
    finally:
        doc.close()


class _RunRepo:
    def __init__(self) -> None:
        self.runs: dict[uuid.UUID, Any] = {}

    async def create(self, run: Any) -> Any:
        run.id = uuid.uuid4()
        run.accepted_count = 0
        run.total_tokens = 0
        self.runs[run.id] = run
        return run

    async def get_by_id(self, rid: uuid.UUID) -> Any:
        return self.runs.get(rid)

    async def update_fields(self, rid: uuid.UUID, **f: Any) -> None:
        for k, v in f.items():
            setattr(self.runs[rid], k, v)

    async def rolling_spend_usd(self, _uid: uuid.UUID, *, window_hours: int = 24) -> float:
        return 0.0


class _MeasRepo:
    def __init__(self) -> None:
        self.rows: list[Any] = []

    async def create_bulk(self, rows: list[Any]) -> list[Any]:
        self.rows.extend(rows)
        return rows

    async def delete_open_proposals(self, _document_id: str, _page: int, *, source: str) -> int:
        return 0


class _Svc(AiPipelineService):
    async def _db_rows(self) -> list[Any]:
        return []


async def _execute(pdf: bytes, scale: float = 10.0) -> tuple[Any, _MeasRepo]:
    runs, meas = _RunRepo(), _MeasRepo()

    class _Docs:
        async def get_by_id(self, _id: uuid.UUID) -> Any:
            return SimpleNamespace(id=_id)

    svc = _Svc(None, run_repo=runs, measurement_repo=meas, doc_repo=_Docs())  # type: ignore[arg-type]
    user = str(uuid.uuid4())
    run = await svc.start_run(
        project_id=uuid.uuid4(),
        document_id=str(uuid.uuid4()),
        page=1,
        profile_key="landscape",
        scale_pixels_per_unit=scale,
        user_id=user,
    )
    page = _page(pdf)
    await svc.execute_run(run.id, user_id=user, pdf_loader=lambda _d, _p: page)
    return runs.runs[run.id], meas


class TestCandidateFilter:
    @pytest.mark.asyncio
    async def test_only_the_real_region_is_proposed(self) -> None:
        run, meas = await _execute(_junk_plan_pdf(), scale=66.0)  # 1:43 on a 72 dpi sheet
        areas = [r for r in meas.rows if r.type == "area"]
        assert len(areas) == 1
        assert areas[0].group_name == "Lawn"
        assert areas[0].measurement_value == pytest.approx(300 * 200 / 66.0**2, rel=0.01)
        stats = run.metadata_["filter"]
        assert stats["kept"] == len(meas.rows)
        assert stats["dropped"]["text_box"] == 1
        assert stats["dropped"]["duplicate"] == 1
        assert stats["dropped"]["tiny"] == 1
        assert stats["dropped"]["page_frame"] == 1
        assert stats["total"] == stats["kept"] + sum(stats["dropped"].values())
        assert run.proposal_count == len(meas.rows)

    def test_vertex_cap_and_unclassified_rule(self) -> None:
        cfg = cf.FilterConfig()
        many = {
            "type": "distance",
            "class_key": "wall",
            "value": 1061.0,
            "points": [{"x": i, "y": 0} for i in range(16100)],
        }
        loose = {"type": "area", "class_key": None, "value": 28.0, "points": [{"x": 0, "y": 0}, {"x": 50, "y": 50}]}
        kept, stats = cf.filter_candidates(
            [many, loose], words=[], page_w=842, page_h=595, has_classes=True, config=cfg
        )
        assert kept == []
        assert stats["dropped"] == {"too_complex": 1, "unclassified": 1}
        cfg_other = cf.FilterConfig(keep_unclassified=True)
        kept, _ = cf.filter_candidates([loose], words=[], page_w=842, page_h=595, has_classes=True, config=cfg_other)
        assert kept == [loose]

    def test_imperial_minimums_are_round_imperial_numbers(self) -> None:
        cfg = cf.FilterConfig.for_units("imperial")
        assert cfg.min_area_m2 * cf.SQFT_PER_M2 == pytest.approx(5.0)
        assert cfg.min_length_m * cf.FT_PER_M == pytest.approx(1.0)
        assert cf.FilterConfig.for_units("metric").min_area_m2 == 0.5


def _rotated(spec: bench.PlanSpec, rotation: int) -> bytes:
    """The plan as a sheet stored turned and shown upright through ``/Rotate``, as CAD exports do."""
    captured: dict[str, str] = {}
    real = bench._page_pdf

    def grab(width: float, height: float, content: str, *a: Any, **k: Any) -> bytes:
        captured["c"] = content
        return real(width, height, content, *a, **k)

    bench._page_pdf = grab  # type: ignore[assignment]
    try:
        bench.render_vector_pdf(spec)
    finally:
        bench._page_pdf = real  # type: ignore[assignment]
    w, h = spec.width, spec.height
    cm, box = {
        0: ("1 0 0 1 0 0", (w, h)),
        90: (f"0 1 -1 0 {h} 0", (h, w)),
        180: (f"-1 0 0 -1 {w} {h}", (w, h)),
        270: (f"0 -1 1 0 0 {w}", (h, w)),
    }[rotation]
    pdf = real(box[0], box[1], f"q {cm} cm\n{captured['c']}\nQ")
    return pdf.replace(b"/Type /Page /Parent", f"/Type /Page /Rotate {rotation} /Parent".encode(), 1)


class TestRotatedSheets:
    @pytest.mark.parametrize("rotation", [0, 90, 180, 270])
    @pytest.mark.asyncio
    async def test_candidates_land_on_their_fill_in_displayed_space(self, rotation: int) -> None:
        spec = bench.landscape_good()
        pdf = _rotated(spec, rotation)
        page = _page(pdf)
        assert (page["page_w"], page["page_h"]) == (spec.width, spec.height)  # shown upright
        res = await pipe.run_pipeline(
            drawings=page["drawings"], words=page["words"], profile=prof_mod.LANDSCAPE, scale=spec.scale
        )
        areas = [c for c in res.candidates if c["type"] == "area"]
        assert len(areas) == 6
        doc = pdf_reader.open_pdf(pdf)
        try:
            img = doc[0].render(dpi=72)
        finally:
            doc.close()
        fills = {a.class_key: a.fill for a in spec.areas}
        for c in areas:
            xs = [p["x"] for p in c["points"]]
            ys = [p["y"] for p in c["points"]]
            # A point well inside the shape: the middle of its box (all fixtures are convex or L-shaped).
            px, py = int(sum(xs) / len(xs)), int(sum(ys) / len(ys))
            off = (py * img.width + px) * 3
            got = tuple(b / 255 for b in img.samples[off : off + 3])
            want = fills[c["class_key"]]
            assert all(abs(g - w) < 0.05 for g, w in zip(got, want, strict=True)), (rotation, c["class_key"], got)

    def test_words_follow_the_rotation(self) -> None:
        pdf = _rotated(bench.landscape_good(), 90)
        doc = pdf_reader.open_pdf(pdf)
        try:
            pg = doc[0]
            plain, shown = pg.words(), pg.words(displayed=True)
            w = pg.rect.width
        finally:
            doc.close()
        assert len(plain) == len(shown)
        # 90 degrees clockwise: displayed x = unrotated page height - y.
        assert shown[0][0] == pytest.approx(w - plain[0][3], abs=0.01)
        assert shown[0][1] == pytest.approx(plain[0][0], abs=0.01)
