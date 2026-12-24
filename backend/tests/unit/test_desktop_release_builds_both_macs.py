"""The desktop release builds macOS for Apple Silicon and for Intel, from one version."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "desktop-release.yml"


def _matrix(job: str) -> list[dict]:
    text = WORKFLOW.read_text(encoding="utf-8")
    job_text = text[text.index(f"\n  {job}:") :]
    if job == "build-tauri":
        # The installer legs are the sidecar legs that built, so the list lives in
        # sidecar-legs and build-tauri may only read what that job picked.
        assert "include: ${{ fromJSON(needs.sidecar-legs.outputs.matrix) }}" in job_text
        legs_text = text[text.index("\n  sidecar-legs:") :]
        match = re.search(r"ALL_LEGS: \$\{\{ .*? \|\| '(\[.*?\])' \}\}", legs_text)
        assert match, "no release matrix in sidecar-legs"
        return json.loads(match.group(1))
    match = re.search(r"include: \$\{\{ fromJSON\(.*? \|\| '(\[.*?\])'\) \}\}", job_text)
    assert match, f"no release matrix in {job}"
    return json.loads(match.group(1))


def test_both_jobs_build_both_macs_and_keep_the_other_targets() -> None:
    for job in ("build-sidecar", "build-tauri"):
        targets = {entry["target"] for entry in _matrix(job)}
        print(job, sorted(targets))
        assert targets == {
            "x86_64-pc-windows-msvc",
            "aarch64-apple-darwin",
            "x86_64-apple-darwin",
            "x86_64-unknown-linux-gnu",
        }


def test_the_intel_entry_runs_on_an_intel_runner() -> None:
    entry = next(e for e in _matrix("build-tauri") if e["target"] == "x86_64-apple-darwin")
    assert entry["os"] == "macos-15-intel"


def test_the_installer_jobs_check_the_sidecar_arrived_whole() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "name: checksum-sidecar-${{ matrix.target }}" in text
    for job in ("build-tauri", "build-linux-rpm"):
        job_text = text[text.index(f"\n  {job}:") :]
        download = job_text.index("name: Download sidecar")
        check = job_text.index('shasum -a 256 -c "$RUNNER_TEMP/sidecar-checksum/sidecar.sha256"')
        assert download < check < job_text.index("name: Make sidecar executable")


def test_the_frozen_sidecar_must_load_the_passkey_library(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.cli import check_passkeys

    ok = check_passkeys()
    assert ok.status == "ok"
    # The workflow greps for exactly these words.
    assert f'*"{ok.message}"*' in WORKFLOW.read_text(encoding="utf-8")

    monkeypatch.setitem(sys.modules, "cbor2", None)
    broken = check_passkeys()
    assert broken.status == "warn"
    assert "cbor2" in broken.message
