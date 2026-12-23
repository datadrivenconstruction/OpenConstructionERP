"""The CI prefetch of pack cost bases survives a dropped connection and still reports a dead one."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from app.modules.costs import router

_SCRIPT = Path(__file__).resolve().parents[1] / "pg" / "prefetch_cost_bases.py"


def _load(path: Path):
    spec = importlib.util.spec_from_file_location(f"_cost_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def prefetch(tmp_path, monkeypatch):
    module = _load(_SCRIPT)
    monkeypatch.setattr(router, "_CWICR_CACHE_DIR", tmp_path)
    monkeypatch.setattr(router, "_BUNDLED_CWICR_DIR", tmp_path / "none")
    monkeypatch.setattr(router, "CWICR_SEARCH_PATHS", [])
    return module.prefetch


def _network(monkeypatch, failures: int) -> list[str]:
    calls: list[str] = []

    def download(url: str, dest: Path, timeout: float = 120.0) -> None:
        calls.append(url)
        if len(calls) <= failures:
            raise httpx.ConnectError("Connection reset by peer")
        dest.write_bytes(b"x" * 2000)

    monkeypatch.setattr(router, "_download_to_file", download)
    return calls


def test_a_reset_connection_is_retried(prefetch, monkeypatch, tmp_path) -> None:
    calls = _network(monkeypatch, failures=2)

    assert prefetch(["NG_LAGOS"], backoff=(0, 0, 0)) == []
    assert len(calls) == 3
    assert (tmp_path / "NG_LAGOS.parquet").is_file()


def test_the_matrix_reads_the_directory_the_workflow_caches() -> None:
    matrix = _load(_SCRIPT.with_name("test_every_pack_cost_base_loads.py"))
    workflow = (_SCRIPT.parents[3] / ".github" / "workflows" / "ci-postgres.yml").read_text(encoding="utf-8")

    cached = "~/" + matrix._CACHE_DIR.relative_to(Path.home()).as_posix()
    assert f"path: {cached}\n" in workflow
    # conftest moves the loader's default away from it, which is why the matrix has to set it back.
    assert router._CWICR_CACHE_DIR != matrix._CACHE_DIR


def test_the_script_starts_in_a_job_with_no_database(tmp_path) -> None:
    """The workflow step runs it bare: no conftest, no DATABASE_URL."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("DATABASE_")}
    env |= {"OE_COST_BASE_IDS": "__none__", "PYTHONPATH": str(_SCRIPT.parents[2])}
    run = subprocess.run([sys.executable, str(_SCRIPT)], env=env, capture_output=True, text=True, timeout=600)
    assert run.returncode == 0, run.stderr[-2000:]


def test_a_base_that_never_downloads_is_reported(prefetch, monkeypatch) -> None:
    calls = _network(monkeypatch, failures=99)

    failed = prefetch(["ZH_SHANGHAI"], backoff=(0, 0))

    assert len(calls) == 3
    assert failed and "ConnectError" in failed[0]
