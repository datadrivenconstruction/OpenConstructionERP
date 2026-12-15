#!/usr/bin/env python3
"""Benchmark the AI takeoff pipeline on generated plans (no customer data).

Runs every synthetic fixture of ``app.modules.takeoff.ai_benchmark`` through the pipeline and
prints recall and area error per plan. Exit code 1 when a "good" plan misses the roadmap gate
(recall >= 90 %, area error <= 2 %) or a "poor" plan presents a quantity as sure.

    python scripts/takeoff_ai_benchmark.py [--ledger results.jsonl]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

GATE_RECALL = 0.90
GATE_AREA_ERROR = 0.02


async def _run_all() -> list[dict]:
    from app.core import pdf_reader
    from app.modules.takeoff import ai_benchmark as bench
    from app.modules.takeoff import ai_pipeline as pipe
    from app.modules.takeoff.ai_profiles import LANDSCAPE

    rows = []
    for make, expect in (
        (bench.landscape_good, "good"),
        (bench.landscape_keynoted, "good"),
        (bench.landscape_poor, "poor"),
    ):
        spec = make()
        pdf = pdf_reader.open_pdf(bench.render_vector_pdf(spec))
        try:
            drawings, words = pdf[0].drawings(), pdf[0].words()
        finally:
            pdf.close()
        res = await pipe.run_pipeline(drawings=drawings, words=words, profile=LANDSCAPE, scale=spec.scale)
        m = bench.score(res.candidates, spec.truth())
        sure_wrong = [c for c in res.candidates if not c.get("unsure")] if expect == "poor" else []
        rows.append(
            {
                "plan": spec.name,
                "quality": res.quality["class"],
                "expected_quality": expect,
                "recall": round(m["recall"], 3),
                "area_error": None if m["area_error"] is None else round(m["area_error"], 4),
                "candidates": len(res.candidates),
                "unsure": m["unsure"],
                "presented_as_sure": len(sure_wrong),
            }
        )
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ledger", help="append one JSON line per plan to this file")
    args = ap.parse_args()
    rows = asyncio.run(_run_all())
    failed = False
    print(f"{'plan':22} {'quality':8} {'recall':>7} {'area err':>9} {'cands':>6} {'unsure':>7}")
    for r in rows:
        err = "-" if r["area_error"] is None else f"{r['area_error'] * 100:.2f}%"
        print(f"{r['plan']:22} {r['quality']:8} {r['recall'] * 100:6.1f}% {err:>9} {r['candidates']:6} {r['unsure']:7}")
        if r["expected_quality"] == "good":
            failed |= r["quality"] != "good" or r["recall"] < GATE_RECALL or (r["area_error"] or 0.0) > GATE_AREA_ERROR
        else:
            failed |= r["quality"] != "poor" or r["presented_as_sure"] > 0
    if args.ledger:
        with open(args.ledger, "a", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")
    print("GATE", "FAILED" if failed else "passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
