# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Running the analysis, caching its result, keeping the user's overrides.

The result of a run is a JSON file next to the stored PDF (it can run to
megabytes on a big set); the document row keeps only what a person decided:
column and kind overrides per schedule, and which proposals were applied to a
bill. Nothing is written to a bill except through ``apply_proposals``.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from app.modules.takeoff.schedules.pipeline import RESULT_VERSION, analyze_pdf

META_KEY = "schedules"
_WORKER = "app.modules.takeoff.schedules.worker"


def cache_path(doc_id: str) -> Path:
    from app.modules.takeoff.service import _takeoff_documents_dir

    return _takeoff_documents_dir() / "schedules" / f"{doc_id}.json"


def read_cache(doc_id: str) -> dict[str, Any] | None:
    p = cache_path(doc_id)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("version") == RESULT_VERSION else None


def write_cache(doc_id: str, result: dict[str, Any]) -> None:
    p = cache_path(doc_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def _run_child(pdf: Path, overrides: dict[str, Any], max_pages: int, timeout: float) -> dict[str, Any]:
    from app.modules.takeoff.service import _backend_root, _pdf_worker_env

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(overrides, fh)
        ov_path = fh.name
    try:
        proc = subprocess.run(
            [sys.executable, "-m", _WORKER, str(pdf), ov_path, str(max_pages)],
            capture_output=True,
            timeout=timeout,
            cwd=str(_backend_root()),
            env=_pdf_worker_env(),
            check=False,
        )
    finally:
        Path(ov_path).unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace")[-400:] or f"worker exited {proc.returncode}")
    return json.loads(proc.stdout.decode("utf-8"))


async def analyze_document(pdf: Path, overrides: dict[str, Any]) -> dict[str, Any]:
    """Run the analysis off the event loop, in a child process where the platform allows it."""
    from app.modules.takeoff.service import _parse_max_pages, _parse_timeout_s, _use_in_process_pdf_parser

    max_pages = _parse_max_pages()
    if _use_in_process_pdf_parser():
        return await asyncio.to_thread(analyze_pdf, str(pdf), max_pages=max_pages, overrides=overrides)
    return await asyncio.to_thread(_run_child, pdf, overrides, max_pages, max(_parse_timeout_s(), 60.0))


def state_of(doc: Any) -> dict[str, Any]:
    meta = doc.metadata_ if isinstance(doc.metadata_, dict) else {}
    st = meta.get(META_KEY)
    return dict(st) if isinstance(st, dict) else {}


def set_state(doc: Any, state: dict[str, Any]) -> None:
    meta = dict(doc.metadata_) if isinstance(doc.metadata_, dict) else {}
    meta[META_KEY] = state
    doc.metadata_ = meta


_OVERRIDE_KEYS = {"kind", "columns", "units", "header_rows"}


def clean_override(raw: dict[str, Any]) -> dict[str, Any]:
    """Keep only the keys the builder understands, with the right shapes."""
    from app.modules.takeoff.schedules.classify import KINDS
    from app.modules.takeoff.schedules.lexicon import ROLE_TERMS

    out: dict[str, Any] = {}
    kind = raw.get("kind")
    if isinstance(kind, str) and kind in KINDS:
        out["kind"] = kind
    cols = raw.get("columns")
    if isinstance(cols, dict):
        out["columns"] = {
            str(int(k)): (v if v in ROLE_TERMS else "") for k, v in cols.items() if str(k).lstrip("-").isdigit()
        }
    units = raw.get("units")
    if isinstance(units, dict):
        out["units"] = {
            str(int(k)): v for k, v in units.items() if str(k).isdigit() and v in ("mm", "cm", "m", "in", "ft")
        }
    hr = raw.get("header_rows")
    if isinstance(hr, list):
        out["header_rows"] = [int(x) for x in hr if isinstance(x, int) and 0 <= x < 200][:3]
    return out
