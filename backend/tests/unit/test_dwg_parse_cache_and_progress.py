"""DWG take-off speed-ups: parse cache by file hash, entity progress, DXF-only conversion."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from app.modules.boq import ddc_runner
from app.modules.dwg_takeoff import service as svc


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("OE_DATA_DIR", str(tmp_path))
    return tmp_path


def _write_dxf(path: Path, lines: int) -> None:
    ezdxf = pytest.importorskip("ezdxf")
    doc = ezdxf.new()
    msp = doc.modelspace()
    for i in range(lines):
        msp.add_line((i, 0), (i, 10), dxfattribs={"layer": "A-WALL" if i % 2 else "A-DOOR"})
    doc.saveas(path)


def test_file_sha256_matches_hashlib(tmp_path: Path) -> None:
    f = tmp_path / "x.dwg"
    f.write_bytes(b"AC1032" + os.urandom(3_000_000))
    assert svc.file_sha256(str(f)) == hashlib.sha256(f.read_bytes()).hexdigest()


def test_cache_miss_returns_none(data_dir: Path) -> None:
    assert svc.load_parse_cache("ab" * 32, "d1/entities.json", "d1/thumbnail.svg") is None


def test_parse_cache_round_trip_restores_entities_and_counts(data_dir: Path, tmp_path: Path) -> None:
    dxf = tmp_path / "plan.dxf"
    _write_dxf(dxf, 30)
    result = svc._process_dxf_sync(str(dxf), "d1/entities.json", "d1/thumbnail.svg")
    h = "cd" * 32
    svc.store_parse_cache(h, result, "d1/entities.json", "d1/thumbnail.svg")

    restored = svc.load_parse_cache(h, "d2/entities.json", "d2/thumbnail.svg")
    assert restored is not None
    assert restored["entity_count"] == result["entity_count"]
    assert {layer["name"] for layer in restored["layers"]} == {layer["name"] for layer in result["layers"]}
    ents_dir = data_dir / "dwg_entities"
    assert json.loads((ents_dir / "d2" / "entities.json").read_text()) == json.loads(
        (ents_dir / "d1" / "entities.json").read_text()
    )
    assert (data_dir / "dwg_thumbnails" / "d2" / "thumbnail.svg").is_file()


def test_reparse_of_a_restored_drawing_leaves_the_cache_intact(data_dir: Path, tmp_path: Path) -> None:
    big, small = tmp_path / "big.dxf", tmp_path / "small.dxf"
    _write_dxf(big, 40)
    _write_dxf(small, 3)
    result = svc._process_dxf_sync(str(big), "d1/entities.json", "d1/thumbnail.svg")
    h = "ef" * 32
    svc.store_parse_cache(h, result, "d1/entities.json", "d1/thumbnail.svg")
    svc.load_parse_cache(h, "d2/entities.json", "d2/thumbnail.svg")

    # d2's entities may be a hard link into the cache; writing d2 must not change the cache.
    svc._process_dxf_sync(str(small), "d2/entities.json", "d2/thumbnail.svg")
    again = svc.load_parse_cache(h, "d3/entities.json", "d3/thumbnail.svg")
    assert again is not None
    assert len(json.loads((data_dir / "dwg_entities" / "d3" / "entities.json").read_text())) == len(result["entities"])


def test_parse_reports_progress_up_to_the_total(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.dwg_takeoff import dxf_processor

    monkeypatch.setattr(dxf_processor, "PROGRESS_EVERY", 10)
    dxf = tmp_path / "plan.dxf"
    _write_dxf(dxf, 45)
    seen: list[tuple[int, int]] = []
    dxf_processor.parse_dxf(str(dxf), lambda done, total: seen.append((done, total)))
    assert seen[0] == (10, 45)
    assert seen[-1] == (45, 45)
    assert all(done <= total for done, total in seen)


def test_takeoff_conversion_skips_the_workbook(tmp_path: Path) -> None:
    src = tmp_path / "a.dwg"
    src.write_bytes(b"AC1032")
    cmd = ddc_runner.build_command("dwg", tmp_path / "dwg2excel", src, tmp_path / "out", dxf_only=True)
    assert "--no-xlsx" in cmd
    assert "--no-xlsx" not in ddc_runner.build_command("dwg", tmp_path / "dwg2excel", src, tmp_path / "out")


def test_dxf_only_run_is_ok_with_a_dxf_and_no_workbook(tmp_path: Path) -> None:
    dxf = tmp_path / "a.dxf"
    dxf.write_text("0\nEOF\n")
    run = ddc_runner.ConverterRun(fmt="dwg", command=[], returncode=0, stdout="", stderr="", dxf_only=True)
    run.outputs["dxf"] = dxf
    assert run.ok
    run_full = ddc_runner.ConverterRun(fmt="dwg", command=[], returncode=0, stdout="", stderr="")
    run_full.outputs["dxf"] = dxf
    assert not run_full.ok
