# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Detector-agnostic scoring: counts (P/R/F1), area and length error, scale accuracy."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


@dataclass
class PRF:
    tp: int = 0
    fp: int = 0
    fn: int = 0

    def add(self, other: PRF) -> None:
        self.tp += other.tp
        self.fp += other.fp
        self.fn += other.fn

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else 1.0

    @property
    def recall(self) -> float:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else 1.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p + r else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "tp": self.tp,
            "fp": self.fp,
            "fn": self.fn,
            "precision": round(self.precision, 4),
            "recall": round(self.recall, 4),
            "f1": round(self.f1, 4),
        }


def match_points(pred: list[tuple[float, float]], truth: list[tuple[float, float, float]]) -> tuple[PRF, list[int]]:
    """One-to-one greedy matching by distance; ``truth`` items are ``(x, y, tolerance)``.

    A second prediction on an already matched truth point is a false positive.
    Returns the counts and the indices of unmatched predictions.
    """
    pairs = []
    for i, (px, py) in enumerate(pred):
        for j, (tx, ty, tol) in enumerate(truth):
            d = math.hypot(px - tx, py - ty)
            if d <= tol:
                pairs.append((d, i, j))
    pairs.sort()
    used_p: set[int] = set()
    used_t: set[int] = set()
    for _, i, j in pairs:
        if i in used_p or j in used_t:
            continue
        used_p.add(i)
        used_t.add(j)
    fp_idx = [i for i in range(len(pred)) if i not in used_p]
    return PRF(len(used_p), len(fp_idx), len(truth) - len(used_t)), fp_idx


def symbol_truth(truth: dict[str, Any], cls: str, seed_inst: dict[str, Any], *, scale_mode: str, scale_tol: float):
    """Instances a correct search from ``seed_inst`` must return, and neutral zones."""
    rec = truth["symbols"][cls]
    base = seed_inst.get("scale", 1.0)
    want = []
    for inst in rec["instances"]:
        rel = inst.get("scale", 1.0) / base
        if scale_mode == "fixed" and abs(rel - 1.0) > scale_tol:
            continue
        want.append((inst["x"], inst["y"], 0.4 * inst["diag"]))
    ignore = [(i["x"], i["y"], 0.4 * i["diag"]) for i in rec.get("ignore", [])]
    return want, ignore


def score_symbol_hits(hits: list[tuple[float, float]], want, ignore) -> PRF:
    kept = [h for h in hits if not any(math.hypot(h[0] - x, h[1] - y) <= tol for x, y, tol in ignore)]
    prf, _ = match_points(kept, want)
    return prf


def rel_err(pred: float, truth: float) -> float:
    return abs(pred - truth) / truth * 100.0 if truth else 0.0


def score_regions(
    pred: list[dict[str, Any]], rooms: list[dict[str, Any]], *, area_tol_pct: float = 3.0
) -> dict[str, Any]:
    """Match predicted regions ``{cx, cy, area_m2}`` to truth rooms by containment of the centre.

    A room is *found* when a prediction centred inside it has area error within
    ``area_tol_pct``; extra predictions on no room, or wrong in area, are false positives.
    """
    prf = PRF()
    errs: list[float] = []
    used: set[int] = set()
    for rm in rooms:
        xs = [p[0] for p in rm["polygon"]]
        ys = [p[1] for p in rm["polygon"]]
        best = None
        for i, p in enumerate(pred):
            if i in used:
                continue
            if min(xs) <= p["cx"] <= max(xs) and min(ys) <= p["cy"] <= max(ys):
                e = rel_err(p["area_m2"], rm["area_m2"])
                if best is None or e < best[0]:
                    best = (e, i)
        if best is not None:
            errs.append(best[0])
            if best[0] <= area_tol_pct:
                prf.tp += 1
                used.add(best[1])
                continue
        prf.fn += 1
    prf.fp = len(pred) - len(used)
    out = prf.to_dict()
    out["area_err_pct_mean"] = round(sum(errs) / len(errs), 3) if errs else None
    return out


def score_lengths(pred: list[float], walls: list[dict[str, Any]], *, tol_pct: float = 5.0) -> dict[str, Any]:
    """Predicted stroke lengths (m) against truth wall run lengths, one-to-one by closeness."""
    truth = sorted(w["length_m"] for w in walls)
    pairs = sorted((abs(p - t) / t, i, j) for i, p in enumerate(pred) for j, t in enumerate(truth) if t > 0)
    up: set[int] = set()
    ut: set[int] = set()
    errs: list[float] = []
    for e, i, j in pairs:
        if e * 100 > tol_pct:
            break
        if i in up or j in ut:
            continue
        up.add(i)
        ut.add(j)
        errs.append(e * 100)
    prf = PRF(len(up), len(pred) - len(up), len(truth) - len(ut))
    out = prf.to_dict()
    out["length_err_pct_mean"] = round(sum(errs) / len(errs), 3) if errs else None
    return out


@dataclass
class Agg:
    """Running aggregate of PRF per group key."""

    groups: dict[str, PRF] = field(default_factory=dict)

    def add(self, key: str, prf: PRF) -> None:
        self.groups.setdefault(key, PRF()).add(prf)
        self.groups.setdefault("ALL", PRF()).add(prf)

    def to_dict(self) -> dict[str, Any]:
        return {k: v.to_dict() for k, v in sorted(self.groups.items())}
