# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Benchmark: drawing or model -> quantities -> bill lines -> cost, scored against truth from the geometry.

Two lanes share one pricing engine (:mod:`app.modules.design.model_pricing`) and one price fixture:

* ``ifc``: a synthetic building (:mod:`.building`) is written as IFC4 text, read by the platform's STEP reader
  (``bim_hub.ifc_processor.process_ifc_file`` with the external converter switched off, so the run needs nothing
  installed), stored the way the model store keeps elements, then priced with the reference mappings.
* ``pdf``: a synthetic sheet (:mod:`.scene`) goes through the production vector path; symbol search counts each
  symbol class from one seed box, the shipped region finder measures each room from one click at its centre, and
  the shipped distance finder gives wall runs. Every detection becomes one element, priced the same way.

Metrics per scene and position: coverage (truth positions that got a priced, non-zero line), quantity and cost error
against truth, the share of lines without a complete source reference, and determinism (shuffled input, same output
hash). Truth is computed from generator parameters, never from what the pipeline reads.
"""

from __future__ import annotations

import json
import math
import random
import statistics
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

from app.modules.design import model_pricing as mp
from app.modules.design.rules import Element

from . import building, detectors, runner, scene

FIXTURE = Path(__file__).parent / "cost_fixture"
IFC_PRESETS = building.PRESETS
PDF_PRESETS = ("clean", "rot90", "imperial", "noise", "touching", "multiscale")
DEV_SEEDS = (11, 12, 13)
HOLDOUT_SEEDS = (5001, 5002)
# STEP entity -> IFC class name as the model store and the rule selectors spell it.
IFC_CLASS = {
    "IFCWALL": "IfcWall",
    "IFCSLAB": "IfcSlab",
    "IFCCOLUMN": "IfcColumn",
    "IFCDOOR": "IfcDoor",
    "IFCWINDOW": "IfcWindow",
}


def load_json(name: str) -> dict[str, Any]:
    return json.loads((FIXTURE / name).read_text(encoding="utf-8"))


def prices() -> tuple[dict[str, mp.PriceRow], str]:
    doc = load_json("prices.json")
    rows = {
        r["id"]: mp.PriceRow(
            id=r["id"],
            code=r["code"],
            unit=r["unit"],
            rate=r["rate"],
            currency=doc["currency"],
            database=doc["database"],
            description=r["description"],
            source="fixture",
            version=doc["version"],
        )
        for r in doc["rows"]
    }
    return rows, doc["currency"]


def mappings(name: str) -> list[dict[str, Any]]:
    return mp.validate_mappings(load_json(name)["mappings"])


# ── IFC lane ────────────────────────────────────────────────────────────────


def read_ifc(text: str) -> list[dict[str, Any]]:
    """Elements as the platform's STEP reader returns them (the external converter is off for reproducibility)."""
    from app.modules.bim_hub import ifc_processor as ip

    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "model.ifc"
        path.write_text(text, encoding="utf-8")
        with mock.patch.object(ip, "_try_cad2data", return_value=None):
            return ip.process_ifc_file(path, Path(d) / "out")["elements"]


def stored_element(row: dict[str, Any]) -> Element:
    props = dict(row.get("properties") or {})
    cls = IFC_CLASS.get(str(props.get("ifc_type", "")).upper())
    if cls:
        props["ifc_class"] = cls
    return Element(row["stable_id"], row.get("element_type"), row.get("storey"), props, row.get("quantities") or {})


def ifc_case(seed: int, preset: str) -> tuple[str, list[Element], dict[str, Decimal]]:
    b = building.generate(seed, preset)
    els = [stored_element(r) for r in read_ifc(b.ifc)]
    return b.truth["scene_id"], els, {k: Decimal(v) for k, v in b.truth["positions"].items()}


# ── PDF lane ────────────────────────────────────────────────────────────────


def _el(key: str, props: dict[str, Any], qty: dict[str, Any]) -> Element:
    return Element(key, None, None, props, qty)


def _room_area(cands: list[dict[str, Any]], room: dict[str, Any]) -> float | None:
    """The region a person gets by clicking the room's centre: the smallest candidate containing the click."""
    xs = [p[0] for p in room["polygon"]]
    ys = [p[1] for p in room["polygon"]]
    cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
    best = None
    for c in cands:
        # the candidate centre must fall in the room and the room centre in the candidate's box of reach
        if min(xs) <= c["cx"] <= max(xs) and min(ys) <= c["cy"] <= max(ys):
            d = abs(c["cx"] - cx) + abs(c["cy"] - cy)
            if best is None or (c["area_m2"], d) < best:
                best = (c["area_m2"], d)
    return best[0] if best else None


def pdf_case(seed: int, preset: str) -> tuple[str, list[Element], dict[str, Decimal]]:
    sc = scene.generate(seed, preset)
    sid = f"sheet-{preset}-{seed}"
    ctx = detectors.load_sheet(sc.pdf, sc.truth)
    els: list[Element] = []
    truth: dict[str, Decimal] = {}
    for cls, spec in sorted(sc.truth["symbols"].items()):
        truth[cls] = Decimal(len(spec["instances"]))
        seed_inst = runner.pick_seed(sc.truth, cls, sid)
        if seed_inst is None:
            continue
        _res, hits = detectors.symbols_search(ctx, seed_inst)
        # A person excludes the legend before counting; its copies are the truth's ignore list.
        legend = [(i["x"], i["y"], 0.4 * i["diag"]) for i in spec.get("ignore", [])]
        hits = [h for h in hits if not any(math.hypot(h[0] - x, h[1] - y) <= t for x, y, t in legend)]
        for i, (x, y) in enumerate(sorted(hits)):
            els.append(_el(f"{sid}:sym:{cls}:{i:04d}", {"category": "symbol", "symbol_class": cls}, {"x": x, "y": y}))
    rooms = sc.truth.get("rooms") or []
    if rooms:
        truth["floor_finish"] = Decimal(str(round(sum(r["area_m2"] for r in rooms), 4)))
        cands = detectors.areas_baseline(ctx)
        for r in rooms:
            a = _room_area(cands, r)
            if a is not None:
                els.append(_el(f"{sid}:room:{r['id']}", {"category": "room"}, {"area_m2": round(a, 4)}))
    if sc.truth.get("walls"):
        truth["wall_run"] = Decimal(str(round(sum(w["length_m"] for w in sc.truth["walls"]), 4)))
        for i, length in enumerate(sorted(detectors.lengths_baseline(ctx))):
            els.append(_el(f"{sid}:seg:{i:05d}", {"category": "wall_segment"}, {"length_m": round(length, 4)}))
    return sid, els, truth


# ── scoring ─────────────────────────────────────────────────────────────────


def _pct(pred: Decimal, want: Decimal) -> float:
    if want == 0:
        return 0.0 if pred == 0 else 100.0
    return float(abs(pred - want) / want * 100)


def truth_cost(code: str, qty: Decimal, maps: dict[str, dict[str, Any]], rows: dict[str, mp.PriceRow]) -> Decimal:
    from app.modules.design import estimate

    m = maps[code]
    row = rows[m["cost_item_id"]]
    rate, _ = estimate.converted_rate(row.rate, row.unit, m["unit"], row.currency)
    return qty * rate


def score_case(
    sid: str,
    elements: list[Element],
    truth: dict[str, Decimal],
    maps: list[dict[str, Any]],
    rows: dict[str, mp.PriceRow],
    currency: str,
    *,
    truth_maps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    out = mp.price(elements, maps, rows, currency=currency, model_id=sid)
    secs = time.perf_counter() - t0
    shuffled = elements[:]
    random.Random(sid).shuffle(shuffled)
    again = mp.price(shuffled, maps[::-1], rows, currency=currency, model_id=sid)
    by = {ln["code"]: ln for ln in out["lines"]}
    tmaps = {m["code"]: m for m in (truth_maps or maps)}
    positions = []
    for code, want in sorted(truth.items()):
        want_cost = truth_cost(code, want, tmaps, rows) if code in tmaps else None
        ln = by.get(code)
        qty = Decimal(ln["quantity"]) if ln and ln["quantity"] is not None else Decimal(0)
        cost = Decimal(ln["total"]) if ln and ln["total"] is not None else Decimal(0)
        covered = bool(ln and ln["status"] == mp.STATUS_PRICED and qty > 0)
        positions.append(
            {
                "position": code,
                "truth_qty": str(want),
                "qty": str(qty),
                "qty_err_pct": round(_pct(qty, want), 3),
                "truth_cost": None if want_cost is None else str(Decimal(want_cost).quantize(Decimal("0.01"))),
                "cost": str(cost.quantize(Decimal("0.01"))),
                "cost_err_pct": None if want_cost is None else round(_pct(cost, want_cost), 3),
                "covered": covered,
            }
        )
    truth_total = sum((Decimal(p["truth_cost"]) for p in positions if p["truth_cost"] is not None), Decimal(0))
    got_total = sum((Decimal(p["cost"]) for p in positions), Decimal(0))
    lines = out["lines"]
    return {
        "scene": sid,
        "positions": positions,
        "coverage": round(sum(p["covered"] for p in positions) / len(positions), 4) if positions else None,
        "no_source_share": _no_source(lines),
        "total_cost_err_pct": round(_pct(got_total, truth_total), 3),
        "element_share_priced": float(out["coverage"]["share_priced"]),
        "deterministic": again["output_hash"] == out["output_hash"],
        "output_hash": out["output_hash"],
        "price_seconds": round(secs, 4),
        "elements": len(elements),
    }


def _no_source(lines: list[dict[str, Any]]) -> float:
    """Share of lines that carry a quantity but not a complete source reference (empty lines carry nothing)."""
    real = [ln for ln in lines if ln["status"] != mp.STATUS_EMPTY]
    return round(sum(not mp.provenance_complete(ln) for ln in real) / len(real), 4) if real else 0.0


def _summary(cases: list[dict[str, Any]]) -> dict[str, Any]:
    if not cases:
        return {}
    pos = [p for c in cases for p in c["positions"]]
    qerr = [p["qty_err_pct"] for p in pos]
    cerr = [p["cost_err_pct"] for p in pos if p["cost_err_pct"] is not None]
    by_pos: dict[str, list[float]] = {}
    for p in pos:
        by_pos.setdefault(p["position"], []).append(p["qty_err_pct"])
    return {
        "scenes": len(cases),
        "positions": len(pos),
        "coverage": round(sum(p["covered"] for p in pos) / len(pos), 4),
        "qty_err_pct": {"median": round(statistics.median(qerr), 3), "mean": round(statistics.mean(qerr), 3)},
        "cost_err_pct": {"median": round(statistics.median(cerr), 3), "mean": round(statistics.mean(cerr), 3)},
        "total_cost_err_pct_mean": round(statistics.mean(c["total_cost_err_pct"] for c in cases), 3),
        "no_source_share": round(statistics.mean(c["no_source_share"] for c in cases), 4),
        "deterministic_rate": round(sum(c["deterministic"] for c in cases) / len(cases), 4),
        "qty_err_pct_by_position": {k: round(statistics.mean(v), 3) for k, v in sorted(by_pos.items())},
    }


def suite(split: str, lane: str, presets: tuple[str, ...] | None = None) -> list[tuple[int, str]]:
    seeds = DEV_SEEDS if split == "dev" else HOLDOUT_SEEDS
    names = presets or (IFC_PRESETS if lane == "ifc" else PDF_PRESETS)
    return [(s, p) for p in names for s in seeds]


def run(
    *,
    split: str = "dev",
    lanes: tuple[str, ...] = ("ifc", "pdf"),
    ifc_mappings: str = "mappings_ifc.json",
    ifc_presets: tuple[str, ...] | None = None,
    pdf_presets: tuple[str, ...] | None = None,
    seeds: int | None = None,
) -> dict[str, Any]:
    """Score the lanes on a split; ``seeds`` limits seeds per preset (the pytest gate uses 1)."""
    rows, currency = prices()
    out: dict[str, Any] = {"task": "cost", "split": split, "engine": mp.ENGINE, "price_fixture": "prices.json"}
    t0 = time.perf_counter()
    if "ifc" in lanes:
        maps = mappings(ifc_mappings)
        ref = mappings("mappings_ifc.json")
        cases = []
        items = suite(split, "ifc", ifc_presets)
        for seed, preset in _limit(items, seeds):
            sid, els, truth = ifc_case(seed, preset)
            c = score_case(sid, els, truth, maps, rows, currency, truth_maps=ref)
            c["preset"] = preset
            cases.append(c)
        out["ifc"] = {
            "mappings": ifc_mappings,
            "all": _summary(cases),
            "by_preset": {
                p: _summary([c for c in cases if c["preset"] == p]) for p in dict.fromkeys(c["preset"] for c in cases)
            },
            "cases": cases,
        }
    if "pdf" in lanes:
        maps = mappings("mappings_pdf.json")
        cases = []
        for seed, preset in _limit(suite(split, "pdf", pdf_presets), seeds):
            sid, els, truth = pdf_case(seed, preset)
            c = score_case(sid, els, truth, maps, rows, currency)
            c["preset"] = preset
            cases.append(c)
        out["pdf"] = {
            "mappings": "mappings_pdf.json",
            "all": _summary(cases),
            "by_preset": {
                p: _summary([c for c in cases if c["preset"] == p]) for p in dict.fromkeys(c["preset"] for c in cases)
            },
            "cases": cases,
        }
    out["seconds"] = round(time.perf_counter() - t0, 2)
    return out


def _limit(items: list[tuple[int, str]], seeds: int | None) -> list[tuple[int, str]]:
    if not seeds:
        return items
    kept: dict[str, int] = {}
    out = []
    for s, p in items:
        if kept.get(p, 0) < seeds:
            kept[p] = kept.get(p, 0) + 1
            out.append((s, p))
    return out


def ledger_line(result: dict[str, Any]) -> dict[str, Any]:
    """What goes into the ledger: summaries only, per-case detail stays in the JSON report."""
    keep = {k: v for k, v in result.items() if k not in ("ifc", "pdf")}
    for lane in ("ifc", "pdf"):
        if lane in result:
            keep[lane] = {"all": result[lane]["all"], "by_preset": result[lane]["by_preset"]}
    return keep
