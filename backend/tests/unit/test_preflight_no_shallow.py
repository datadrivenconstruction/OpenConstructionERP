"""The local preflight must never change the depth or refs of the developer's clone."""

import importlib.util
import re
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "preflight.py"
_spec = importlib.util.spec_from_file_location("preflight_script", _SCRIPT)
preflight = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(preflight)

_BAD = re.compile(r"git\s+fetch|--depth|--shallow|--deepen|--unshallow")


def test_local_only_strips_fetch_but_keeps_guard():
    body = 'x=1\n[ -z "$B" ] || git fetch --no-tags --depth=1 origin "$B" || true\npython scripts/g.py'
    out = preflight.local_only(body)
    assert not _BAD.search(out)
    assert out.endswith("python scripts/g.py")
    assert out.splitlines()[1].endswith("|| : || true")


def test_local_only_strips_bare_fetch_line():
    out = preflight.local_only('if a; then\n  git fetch --no-tags --depth=1 origin "$b"\n  python s.py\nfi')
    assert not _BAD.search(out)
    assert "python s.py" in out


def test_no_collected_step_issues_a_fetch_or_shallow_command():
    steps = preflight.collect()
    assert steps
    for name, body in steps:
        assert not _BAD.search(preflight.local_only(body)), name
