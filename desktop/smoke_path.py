# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Walk the drawing-to-bid path against an installed copy of the app (RFC 38 T17).

Install the desktop package, start it, then point this at the port it serves:

    python desktop/smoke_path.py --url http://127.0.0.1:8000 --engines chromium,webkit,edge

It first asks /api/health and refuses a body the launcher itself would refuse, then runs
the drawing-to-bid and first-run specs once per browser engine and prints one line per
engine. It does not install anything and does not start the app: opening the installer
and the first window stay with a person (see the T17 checklist in the PR).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
CONFIG = "playwright.drawing-to-bid.config.ts"

# User-facing browser -> Playwright project in CONFIG.
ENGINES = {
    "chromium": "chromium",
    "chrome": "chromium",
    "firefox": "firefox",
    "safari": "webkit",
    "webkit": "webkit",
    "edge": "edge",
}

_spec = importlib.util.spec_from_file_location("health_verdict", Path(__file__).with_name("health_verdict.py"))
health_verdict = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(health_verdict)


def fetch_health(url: str) -> str:
    with urllib.request.urlopen(url.rstrip("/") + "/api/health", timeout=5) as res:  # noqa: S310 - local URL
        return res.read().decode("utf-8", "replace")


def wait_for_app(
    url: str,
    timeout: float = 120.0,
    fetch: Callable[[str], str] = fetch_health,
    sleep: Callable[[float], None] = time.sleep,
) -> str | None:
    """None when the app answers a body the launcher would open; else the reason it did not."""
    deadline = time.monotonic() + timeout
    reason = "the app never answered /api/health"
    while True:
        try:
            body = fetch(url)
            fault = health_verdict.verdict(body)
            if fault is None and json.loads(body).get("status") in ("ok", "healthy", "degraded"):
                return None
            reason = fault or "the app is still starting"
        except Exception as exc:  # noqa: BLE001 - any failure to answer is the same verdict
            reason = f"the app does not answer: {exc}"
        if time.monotonic() >= deadline:
            return reason
        sleep(2.0)


def engine_command(engine: str, url: str) -> tuple[list[str], dict[str, str]]:
    project = ENGINES.get(engine.lower())
    if project is None:
        raise SystemExit(f"unknown engine {engine!r}; use one of {', '.join(sorted(ENGINES))}")
    argv = ["npx", "playwright", "test", f"--config={CONFIG}", f"--project={project}"]
    return argv, {"OE_TEST_BASE_URL": url, "OE_TEST_API_URL": url}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--engines", default="chromium")
    ap.add_argument("--wait", type=float, default=120.0, help="seconds to wait for /api/health")
    args = ap.parse_args(argv)

    reason = wait_for_app(args.url, args.wait)
    if reason:
        print(f"NOT READY: {reason}")
        return 2
    failed = 0
    for engine in [e.strip() for e in args.engines.split(",") if e.strip()]:
        cmd, extra = engine_command(engine, args.url)
        run = subprocess.run(cmd, cwd=FRONTEND, env={**os.environ, **extra}, shell=os.name == "nt", check=False)  # noqa: S603
        print(f"{'PASS' if run.returncode == 0 else 'FAIL'}  {engine}")
        failed += run.returncode != 0
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
