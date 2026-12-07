# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Run detectors over a suite and report metrics; append one line to the ledger."""

from __future__ import annotations

import json
import random
import statistics
import subprocess
import time
from pathlib import Path
from typing import Any

from app.modules.takeoff.vector.symbols import SearchParams

from . import corpus, detectors, metrics, scene

LEDGER = Path(__file__).parent / "ledger.jsonl"
ALL_TASKS = ("symbols", "scale", "areas", "lengths")


def _git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=10, check=False
        ).stdout.strip()
    except OSError:
        return ""


def _sheets(suite: str, split: str, real: bool, presets: set[str] | None = None):
    for preset, seed in corpus.suite_items(suite, split):
        if presets and preset not in presets:
            continue
        sc = scene.generate(seed, preset)
        yield f"{preset}-{seed}", preset, sc.pdf, sc.truth
    if real:
        for name, pdf, truth in corpus.load_real():
            yield name, "real", pdf, truth


def pick_seed(truth: dict[str, Any], cls: str, scene_id: str) -> dict[str, Any] | None:
    inst = truth["symbols"][cls]["instances"]
    if len(inst) < 2:
        return None
    return inst[random.Random(f"{scene_id}:{cls}").randrange(len(inst))]


def run(
    *,
    suite: str = "quick",
    split: str = "dev",
    tasks: tuple[str, ...] = ALL_TASKS,
    modes: tuple[str, ...] = ("box",),
    scale_mode: str = "fixed",
    baseline: bool = False,
    real: bool = True,
    params: SearchParams | None = None,
    classes: set[str] | None = None,
    presets: set[str] | None = None,
) -> dict[str, Any]:
    params = params or SearchParams(scale_mode=scale_mode)
    sym = {m: metrics.Agg() for m in modes}
    base = metrics.Agg()
    secs: list[float] = []
    scale_ok = scale_n = 0
    scale_errs: list[float] = []
    area_tot = metrics.PRF()
    area_errs: list[float] = []
    len_tot = metrics.PRF()
    len_errs: list[float] = []
    extract_secs: list[float] = []
    failures: list[dict[str, Any]] = []
    n_sheets = 0
    for sid, preset, pdf, truth in _sheets(suite, split, real, presets):
        n_sheets += 1
        ctx = detectors.load_sheet(pdf, truth)
        extract_secs.append(ctx.seconds_extract)
        if "symbols" in tasks:
            for cls in truth["symbols"]:
                if classes and cls not in classes:
                    continue
                seed_inst = pick_seed(truth, cls, sid)
                if seed_inst is None:
                    continue
                want, ignore = metrics.symbol_truth(
                    truth, cls, seed_inst, scale_mode=params.scale_mode, scale_tol=params.scale_tol
                )
                for mode in modes:
                    t0 = time.perf_counter()
                    res, hits = detectors.symbols_search(ctx, seed_inst, mode=mode, params=params)
                    secs.append(time.perf_counter() - t0)
                    prf = metrics.score_symbol_hits(hits, want, ignore)
                    sym[mode].add(preset, prf)
                    if prf.fp or prf.fn:
                        failures.append(
                            {"scene": sid, "class": cls, "mode": mode, "tp": prf.tp, "fp": prf.fp, "fn": prf.fn}
                        )
                if baseline:
                    base.add(
                        preset, metrics.score_symbol_hits(detectors.symbols_baseline(ctx, seed_inst), want, ignore)
                    )
        if "scale" in tasks:
            got = detectors.scale_from_text(ctx)
            want_ratio = truth["scale"]["ratio"]
            scale_n += 1
            if not truth["scale"].get("text_present", True):
                scale_ok += got is None  # abstaining is the right answer
                scale_errs.append(0.0 if got is None else metrics.rel_err(got, want_ratio))
            else:
                scale_ok += got == want_ratio
                scale_errs.append(metrics.rel_err(got, want_ratio) if got else 100.0)
        if "areas" in tasks and truth.get("rooms"):
            r = metrics.score_regions(detectors.areas_baseline(ctx), truth["rooms"])
            area_tot.add(metrics.PRF(r["tp"], r["fp"], r["fn"]))
            if r["area_err_pct_mean"] is not None:
                area_errs.append(r["area_err_pct_mean"])
        if "lengths" in tasks and truth.get("walls"):
            r = metrics.score_lengths(detectors.lengths_baseline(ctx), truth["walls"])
            len_tot.add(metrics.PRF(r["tp"], r["fp"], r["fn"]))
            if r["length_err_pct_mean"] is not None:
                len_errs.append(r["length_err_pct_mean"])

    out: dict[str, Any] = {"suite": suite, "split": split, "sheets": n_sheets, "scale_mode": params.scale_mode}
    if "symbols" in tasks:
        out["symbols"] = {m: a.to_dict() for m, a in sym.items()}
        if baseline:
            out["symbols_baseline"] = base.to_dict()
        if secs:
            out["symbol_search_seconds"] = {
                "median": round(statistics.median(secs), 3),
                "p95": round(sorted(secs)[int(0.95 * (len(secs) - 1))], 3),
                "max": round(max(secs), 3),
                "n": len(secs),
            }
        out["symbol_failures"] = failures[:40]
    if "scale" in tasks:
        out["scale"] = {
            "exact_rate": round(scale_ok / scale_n, 4) if scale_n else None,
            "mean_err_pct": round(statistics.mean(scale_errs), 3) if scale_errs else None,
            "n": scale_n,
        }
    if "areas" in tasks:
        out["areas_baseline"] = {
            **area_tot.to_dict(),
            "area_err_pct_mean": round(statistics.mean(area_errs), 3) if area_errs else None,
        }
    if "lengths" in tasks:
        out["lengths_baseline"] = {
            **len_tot.to_dict(),
            "length_err_pct_mean": round(statistics.mean(len_errs), 3) if len_errs else None,
        }
    out["extract_seconds_median"] = round(statistics.median(extract_secs), 3) if extract_secs else None
    return out


def append_ledger(result: dict[str, Any], label: str, path: Path | None = None) -> None:
    line = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "git": _git_sha(),
        "label": label,
        **{k: v for k, v in result.items() if k != "symbol_failures"},
    }
    with (path or LEDGER).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, sort_keys=True) + "\n")
