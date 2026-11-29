"""Bring an imported CWICR region up to the current data revision.

Usage (from ``backend/``)::

    python -m app.scripts.backfill_cwicr_variants --region DE_BERLIN           # dry run
    python -m app.scripts.backfill_cwicr_variants --region DE_BERLIN --apply   # write

Reads the region's parquet (local copy, cache, or download, like the importer) and
adds what a row lacks: variants and their statistics on positions and components,
position facts (labour hours by trade, crew, mass, MasterFormat), machine class and
operator grade on resources, and ``price_as_of`` from the parquet's conversion date.
Present values, other fields and non-CWICR rows are never touched.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--region", required=True, help="Region id, for example DE_BERLIN")
    parser.add_argument("--apply", action="store_true", help="Write the changes (default: dry run)")
    parser.add_argument("--parquet", type=Path, help="Use this parquet instead of locating the region's file")
    parser.add_argument("--database-url", help="Sync SQLAlchemy URL (default: DATABASE_SYNC_URL or settings)")
    args = parser.parse_args(argv)

    from app.config import get_settings
    from app.modules.costs import cwicr_variants

    parquet = args.parquet
    if parquet is None:
        from app.modules.costs.router import _find_cwicr_file

        parquet = asyncio.run(_find_cwicr_file(args.region))
    if not parquet or not Path(parquet).is_file():
        print(f"No parquet found for {args.region}", file=sys.stderr)
        return 2
    url = args.database_url or os.environ.get("DATABASE_SYNC_URL") or get_settings().database_sync_url

    def show(code: str, what: list[str]) -> None:
        print(f"{'update' if args.apply else 'would update'}  {code}  {', '.join(what)}")

    result = cwicr_variants.backfill_region_variants(url, args.region, parquet, apply=args.apply, on_change=show)
    print(
        f"{args.region}: {result['rows_changed']} rows {'changed' if args.apply else 'would change'} "
        f"of {result['rows_scanned']} scanned; positions filled {result['positions_filled']}, "
        f"components stamped {result['components_stamped']}, facts filled {result['facts_filled']}, "
        f"price dates {result['price_dates']}" + ("" if args.apply else " (dry run, pass --apply to write)")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
