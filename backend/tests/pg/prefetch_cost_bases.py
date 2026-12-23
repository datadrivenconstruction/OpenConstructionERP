# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Download this shard's cost bases before the matrix runs, retrying a dropped connection.

The matrix measures loading, not GitHub's availability on one attempt. This goes
through the loader's own lookup, so a wrong mapping or a missing file still fails.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time

# Importing the router builds the database engine, which refuses to exist without
# a PostgreSQL URL. Nothing here connects.
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://prefetch@localhost/prefetch")

from app.modules.costs import router  # noqa: E402

BACKOFF_S: tuple[float, ...] = (10, 30, 60, 120)


def prefetch(db_ids: list[str], backoff: tuple[float, ...] = BACKOFF_S) -> list[str]:
    """Return one message per id that no attempt could fetch."""
    failed = []
    for db_id in db_ids:
        for pause in (*backoff, None):
            path = asyncio.run(router._find_cwicr_file(db_id))
            if path:
                print(f"{db_id}: {path}", flush=True)
                break
            error = router._LAST_DOWNLOAD_ERROR.get(db_id, "not found")
            print(f"{db_id}: {error}", flush=True)
            if pause is None:
                failed.append(f"{db_id}: {error}")
            else:
                time.sleep(pause)
    return failed


def main() -> int:
    from test_every_pack_cost_base_loads import _db_ids

    failed = prefetch(_db_ids())
    for line in failed:
        print(f"::error::{line}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
