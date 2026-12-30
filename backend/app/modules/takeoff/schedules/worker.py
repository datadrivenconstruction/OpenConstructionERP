# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Child process for the schedule analysis, same isolation as the upload parser.

    python -m app.modules.takeoff.schedules.worker <pdf_path> [overrides_json_path] [max_pages]

Prints one JSON object on stdout. A crash or an out-of-memory in the PDF libraries
kills only this process.
"""

from __future__ import annotations

import json
import sys

# Below the parent's shortest timeout (60 s), which would otherwise lose the whole set.
_READ_BUDGET_S = 40.0


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        sys.stderr.write("usage: worker <pdf_path> [overrides_json_path] [max_pages]\n")
        return 2
    from app.modules.takeoff.pdf_extract_worker import _apply_memory_rlimit
    from app.modules.takeoff.schedules.pipeline import analyze_pdf

    _apply_memory_rlimit()
    overrides = None
    if len(argv) > 2 and argv[2] and argv[2] != "-":
        with open(argv[2], encoding="utf-8") as fh:
            overrides = json.load(fh)
    max_pages = int(argv[3]) if len(argv) > 3 and argv[3].isdigit() else None
    try:
        result = analyze_pdf(argv[1], max_pages=max_pages, overrides=overrides, budget_s=_READ_BUDGET_S)
    except Exception as exc:  # noqa: BLE001 - reported to the parent, which degrades
        sys.stderr.write(f"{type(exc).__name__}: {exc}\n")
        return 1
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
