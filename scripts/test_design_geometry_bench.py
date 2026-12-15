"""Tests for the design geometry bench: GLB determinism, result parsing, ledger lines.

Run::

    python -m pytest scripts/test_design_geometry_bench.py
"""

from __future__ import annotations

import importlib.util
import json
import struct
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location("dgb", Path(__file__).with_name("design_geometry_bench.py"))
dgb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dgb)

GOOD = dict.fromkeys(dgb.METRICS, 1.5)


def test_glb_is_deterministic_and_well_formed():
    a, b = dgb.build_glb(5, 2), dgb.build_glb(5, 2)
    assert a == b
    magic, version, total = struct.unpack_from("<III", a)
    assert (magic, version, total) == (0x46546C67, 2, len(a))
    jlen, jtype = struct.unpack_from("<II", a, 12)
    doc = json.loads(a[20 : 20 + jlen])
    assert [n["name"] for n in doc["nodes"]] == [dgb.element_key(i) for i in range(5)]
    assert len(a) % 4 == 0


def test_parse_results_reads_metrics_and_fixture(tmp_path):
    (tmp_path / "small.json").write_text(json.dumps({"metrics": GOOD}))
    rows = dgb.parse_results(tmp_path, {"small": {"size": "small", "revision_id": "r1", "glb_sha256": "ab"}})
    assert len(rows) == 1
    assert rows[0]["model"]["revision_id"] == "r1"
    assert rows[0]["metrics"]["orbit_fps"] == 1.5


def test_parse_results_rejects_missing_metric(tmp_path):
    bad = dict(GOOD)
    del bad["edit_p95_ms"]
    (tmp_path / "large.json").write_text(json.dumps({"metrics": bad}))
    with pytest.raises(ValueError, match="edit_p95_ms"):
        dgb.parse_results(tmp_path, {})


def test_ledger_one_line_per_model_and_append(tmp_path):
    rows = [{"model": {"size": s}, "metrics": GOOD} for s in ("small", "medium")]
    lines = dgb.ledger_lines(rows, commit="abc", dirty=False, machine={"cores": 4}, ts="2026-01-01T00:00:00Z")
    assert len(lines) == 2
    led = tmp_path / "sub" / "l.jsonl"
    dgb.append_ledger(lines, led)
    dgb.append_ledger(lines[:1], led)
    got = [json.loads(x) for x in led.read_text().splitlines()]
    assert len(got) == 3
    assert got[0]["commit"] == "abc" and got[0]["machine"] == {"cores": 4} and got[1]["model"]["size"] == "medium"
