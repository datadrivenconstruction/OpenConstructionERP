"""The nightly's shard balancing: a cancelled shard must not stay unbalanced."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from tests.nightly_split import merge

_BACKEND = Path(__file__).resolve().parents[2]


def _run(root: Path, *args: str, log: Path | None = None) -> str:
    env = {**os.environ, "PYTHONPATH": str(_BACKEND)}
    env.pop("OE_DURATIONS_LOG", None)
    if log:
        env["OE_DURATIONS_LOG"] = str(log)
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "tests.nightly_split", "-p", "no:cacheprovider", "-q", *args],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout + done.stderr


def _tree(root: Path) -> None:
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    for folder, count in (("integration", 2), ("unit", 80)):
        target = root / "tests" / folder
        target.mkdir(parents=True)
        body = "".join(f"def test_{folder}_{i}():\n    pass\n\n" for i in range(count))
        (target / f"test_{folder}.py").write_text(body, encoding="utf-8")


def test_unrecorded_integration_tests_weigh_more_than_unit_tests(tmp_path: Path) -> None:
    _tree(tmp_path)

    # 2 x 4.0s against 80 x 0.1s: two equal shards, not 41 tests each.
    first = _run(tmp_path, "--splits", "2", "--group", "1", "--collect-only")
    assert "test_integration_1" in first
    assert "test_unit_0" not in first


def test_times_are_written_while_the_run_is_still_going(tmp_path: Path) -> None:
    _tree(tmp_path)
    # The second test reads the log: the first test's line is there already.
    (tmp_path / "tests" / "unit" / "test_unit.py").write_text(
        "import os\n\ndef test_a():\n    pass\n\n"
        "def test_b():\n    assert 'test_a' in open(os.environ['OE_DURATIONS_LOG']).read()\n",
        encoding="utf-8",
    )

    out = _run(tmp_path, "tests/unit", log=tmp_path / "log.jsonl")

    assert "2 passed" in out, out


def test_merge_keeps_unmeasured_tests_and_survives_a_torn_line(tmp_path: Path) -> None:
    previous = tmp_path / "durations.json"
    previous.write_text(json.dumps({"a": 9.0, "not_run_tonight": 7.0}), encoding="utf-8")
    log = tmp_path / "shard.jsonl"
    log.write_text('["a", 1.0]\n["a", 0.5]\n["b", 2.0]\n["c", 3', encoding="utf-8")

    assert merge(str(previous), [str(log)], str(previous)) == 3
    assert json.loads(previous.read_text(encoding="utf-8")) == {"a": 1.5, "b": 2.0, "not_run_tonight": 7.0}
