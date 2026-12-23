# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Every module manifest declares a maturity, and the generated matrix and counts agree with the tree."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "module_maturity.py"
_spec = importlib.util.spec_from_file_location("module_maturity", _SCRIPT)
assert _spec and _spec.loader, f"script not found at {_SCRIPT}"
mm = importlib.util.module_from_spec(_spec)
sys.modules["module_maturity"] = mm
_spec.loader.exec_module(mm)


def _tree(tmp_path: Path, body: str) -> Path:
    mod = tmp_path / "modules" / "demo"
    mod.mkdir(parents=True)
    (mod / "manifest.py").write_text(f"manifest = ModuleManifest(\n    name='oe_demo',\n{body})\n", encoding="utf-8")
    return tmp_path / "modules"


def test_manifest_without_maturity_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mm, "MODULES_DIR", _tree(tmp_path, "    version='1',\n"))
    problems = mm.check()
    assert any(p.startswith("demo:") and "no maturity" in p for p in problems)


def test_manifest_with_unknown_maturity_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mm, "MODULES_DIR", _tree(tmp_path, "    maturity='gold',\n"))
    problems = mm.check()
    assert any("demo:" in p and "'gold'" in p for p in problems)


def test_count_claim_must_equal_generated_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "README.md").write_text("Ships 240+ modules and All 12 Modules.\n", encoding="utf-8")
    monkeypatch.setattr(mm, "ROOT", tmp_path)
    assert mm.count_claims(275) and "240+ modules" in mm.count_claims(275)[0]
    (tmp_path / "README.md").write_text("Ships 275 modules.\n", encoding="utf-8")
    assert mm.count_claims(275) == []


def test_every_shipped_manifest_declares_a_valid_maturity() -> None:
    names = mm.module_dirs()
    assert len(names) > 200
    bad = [n for n in names if mm.manifest_facts(n)["maturity"] not in mm.LEVELS]
    assert bad == []


def test_generated_matrix_and_counts_match_the_tree() -> None:
    assert mm.check() == []


def test_loader_reports_maturity_and_defaults_unlabelled_to_experimental() -> None:
    from app.core.module_loader import ModuleLoader, ModuleManifest

    loader = ModuleLoader()
    loader._manifests["oe_a"] = ModuleManifest(name="oe_a", version="1", display_name="A", maturity="stable")
    loader._manifests["oe_b"] = ModuleManifest(name="oe_b", version="1", display_name="B")
    got = {m["name"]: m["maturity"] for m in loader.list_modules()}
    assert got == {"oe_a": "stable", "oe_b": "experimental"}


_PLAIN = {"category": "business", "auto_install": False}
_CORE = {"category": "core", "auto_install": True}


def _ev(ep: int, tf: int, api: int = 0, e2e: int = 0) -> dict:
    return {"endpoints": ep, "test_files": tf, "api_test_files": api, "e2e_specs": e2e}


def test_three_test_files_are_at_least_beta() -> None:
    assert mm.suggest(_ev(1, 3), _PLAIN, "thin")[0] == "beta"
    assert mm.suggest(_ev(1, 2), _PLAIN, "thin")[0] == "experimental"


def test_stable_needs_core_api_tests_a_browser_spec_and_depth() -> None:
    assert mm.suggest(_ev(5, 5, 1, 1), _CORE, "x")[0] == "stable"
    assert mm.suggest(_ev(5, 4, 1, 1), _CORE, "x")[0] == "beta"
    assert mm.suggest(_ev(50, 50, 5, 5), _PLAIN, "x")[0] == "beta"


def test_owner_promoted_modules_are_stable() -> None:
    for name in ("einvoice", "us_pack", "dach_pack", "uk_pack", "measurement", "reconciliation", "takeoff"):
        assert mm.suggest(_ev(0, 1), _PLAIN, name)[0] == "stable"


def test_wizard_label_must_match_its_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mm, "MODULES_DIR", _tree(tmp_path, "    maturity='beta',\n"))
    wiz = tmp_path / "wizardMaturity.tsx"
    wiz.write_text(
        "  a: { module: 'demo', maturity: 'stable' },\n"
        "  b: { module: 'demo', maturity: 'beta' },\n"
        "  c: { module: null, maturity: 'beta' },\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(mm, "WIZARD_FILE", wiz)
    problems = mm.wizard_problems()
    assert len(problems) == 1 and problems[0].startswith("wizard a:")
