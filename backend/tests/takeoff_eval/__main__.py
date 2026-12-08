# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""CLI: ``python -m tests.takeoff_eval run|gen|list|cost|gen-ifc`` (from the ``backend`` directory)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from app.modules.takeoff.vector.symbols import SearchParams

from . import runner, scene


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="takeoff_eval")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="score detectors on a suite")
    r.add_argument("--suite", default="quick", choices=["quick", "full", "huge"])
    r.add_argument("--split", default="dev", choices=["dev", "holdout"])
    r.add_argument("--tasks", default=",".join(runner.ALL_TASKS))
    r.add_argument("--modes", default="box", help="symbol seed modes: box,click")
    r.add_argument("--scale-mode", default="fixed", choices=["fixed", "any"])
    r.add_argument("--baseline", action="store_true", help="also score the shipped size-signature search")
    r.add_argument("--no-real", action="store_true")
    r.add_argument("--classes", default="", help="comma list of symbol classes")
    r.add_argument("--presets", default="", help="comma list of presets")
    r.add_argument("--tol", type=float, default=0.0, help="match radius multiplier override")
    r.add_argument("--ledger", action="store_true", help="append the result to ledger.jsonl")
    r.add_argument("--label", default="")
    r.add_argument("--json", default="", help="write full result here")
    g = sub.add_parser("gen", help="write a synthetic sheet and its truth")
    g.add_argument("--preset", default="clean", choices=sorted(scene.PRESETS))
    g.add_argument("--seed", type=int, default=1)
    g.add_argument("--out", required=True)
    sub.add_parser("list", help="list presets")
    c = sub.add_parser("cost", help="score drawing/model -> quantities -> cost against truth")
    c.add_argument("--split", default="dev", choices=["dev", "holdout"])
    c.add_argument("--lanes", default="ifc,pdf")
    c.add_argument("--ifc-mappings", default="mappings_ifc.json", help="file in cost_fixture/")
    c.add_argument("--seeds", type=int, default=0, help="seeds per preset (0 = all of the split)")
    c.add_argument("--ledger", action="store_true", help="append the summary to ledger.jsonl")
    c.add_argument("--label", default="local")
    c.add_argument("--json", default="", help="write the full result (per case) here")
    c.add_argument("--report", default="", help="write <label>.md and <label>.html into this directory")
    gi = sub.add_parser("gen-ifc", help="write a synthetic building as IFC and its truth")
    gi.add_argument("--preset", default="clean")
    gi.add_argument("--seed", type=int, default=11)
    gi.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd in ("cost", "gen-ifc"):
        return _cost(a)
    if a.cmd == "list":
        for name, p in scene.PRESETS.items():
            print(f"{name:12s} {p.sheet:7s} 1:{p.ratio:<4d} {','.join(p.tags)}")
        return 0
    if a.cmd == "gen":
        sc = scene.generate(a.seed, a.preset)
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{a.preset}-{a.seed}.pdf").write_bytes(sc.pdf)
        (out / f"{a.preset}-{a.seed}.truth.json").write_text(json.dumps(sc.truth, indent=1), encoding="utf-8")
        print(out / f"{a.preset}-{a.seed}.pdf")
        return 0
    res = runner.run(
        suite=a.suite,
        split=a.split,
        tasks=tuple(t for t in a.tasks.split(",") if t),
        modes=tuple(m for m in a.modes.split(",") if m),
        scale_mode=a.scale_mode,
        baseline=a.baseline,
        real=not a.no_real,
        classes=set(filter(None, a.classes.split(","))) or None,
        presets=set(filter(None, a.presets.split(","))) or None,
        params=SearchParams(scale_mode=a.scale_mode, tolerance=a.tol) if a.tol else None,
    )
    if a.ledger:
        runner.append_ledger(res, a.label)
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k != "symbol_failures"}, indent=1))
    return 0
    print(json.dumps({k: v for k, v in res.items() if k != "symbol_failures"}, indent=1))
    for f in res.get("symbol_failures", [])[:15]:
        print("miss", f)
    return 0


def _cost(a: argparse.Namespace) -> int:
    # The pricing code imports the model store, whose module wants a PostgreSQL URL; nothing ever connects.
    os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://offline:offline@127.0.0.1:1/offline")
    from . import building, cost, report

    if a.cmd == "gen-ifc":
        b = building.generate(a.seed, a.preset)
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        stem = b.truth["scene_id"]
        (out / f"{stem}.ifc").write_text(b.ifc, encoding="utf-8")
        (out / f"{stem}.truth.json").write_text(json.dumps(b.truth, indent=1), encoding="utf-8")
        print(out / f"{stem}.ifc")
        return 0
    res = cost.run(
        split=a.split,
        lanes=tuple(x for x in a.lanes.split(",") if x),
        ifc_mappings=a.ifc_mappings,
        seeds=a.seeds or None,
    )
    if a.ledger:
        runner.append_ledger({**cost.ledger_line(res)}, a.label)
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1), encoding="utf-8")
    if a.report:
        for p in report.write(res, a.label, Path(a.report), runner._git_sha()):
            print(p)
    print(json.dumps({k: (v["all"] if isinstance(v, dict) and "all" in v else v) for k, v in res.items()}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
