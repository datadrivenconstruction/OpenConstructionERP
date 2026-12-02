"""Keep a permanent daily record of GitHub clones and views.

GitHub serves traffic for the last 14 days only, so anything not saved is gone.
This merges the current window into docs/traffic/{clones,views}.csv
(date,count,uniques). The newest day is still partial when fetched, so a day
seen twice keeps the larger figures.

Usage:
    GH_TOKEN=... python scripts/archive_github_traffic.py

The token needs push access to the repository: the traffic API refuses the
default Actions token.
"""

from __future__ import annotations

import csv
import json
import os
import sys
import urllib.request
from datetime import UTC, date, datetime
from pathlib import Path

REPO = "datadrivenconstruction/OpenConstructionERP"
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "traffic"
README = ROOT / "README.md"
# The chart goes live once a week of history has been archived on top of the first 14-day window.
PUBLISH_FROM = date(2026, 12, 9)
START, END = "<!-- clones-chart:start -->", "<!-- clones-chart:end -->"


def _get(kind: str) -> list[dict]:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise SystemExit("GH_TOKEN with push access is required for the traffic API")
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/traffic/{kind}",
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Authorization": f"Bearer {token}",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())[kind]


def merge(kind: str) -> tuple[int, int]:
    path = OUT / f"{kind}.csv"
    rows: dict[str, tuple[int, int]] = {}
    if path.exists():
        with path.open(encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                rows[r["date"]] = (int(r["count"]), int(r["uniques"]))
    for d in _get(kind):
        day = d["timestamp"][:10]
        old = rows.get(day, (0, 0))
        rows[day] = (max(old[0], d["count"]), max(old[1], d["uniques"]))
    OUT.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["date", "count", "uniques"])
        for day in sorted(rows):
            w.writerow([day, *rows[day]])
    return len(rows), sum(c for c, _ in rows.values())


def publish_clones(today: date) -> None:
    """Render the cumulative clones chart and fill the README block between the markers."""
    sys.path.insert(0, str(ROOT / "scripts"))
    from render_readme_growth_charts import MONTHS, THEMES, render

    with (OUT / "clones.csv").open(encoding="utf-8", newline="") as f:
        rows = [(date.fromisoformat(r["date"]), int(r["count"])) for r in csv.DictReader(f)]
    total, series = 0, []
    for d, n in rows:
        total += n
        series.append((d, total))
    for theme in THEMES:
        (ROOT / "docs" / "readme-charts" / f"clone-history-{theme}.svg").write_text(
            render(series, rows[0][0], today, theme, "clones"), encoding="utf-8"
        )
    since = f"{rows[0][0].day} {MONTHS[rows[0][0].month - 1]} {rows[0][0].year}"
    block = "\n".join(
        [
            START,
            "### Git clones",
            "",
            f"<sub>Every git clone GitHub counted since {since}, archived daily (GitHub itself keeps 14 days). "
            "Includes automated clones; not added to the download total.</sub>",
            "",
            "<picture>",
            '  <source media="(prefers-color-scheme: dark)" srcset="docs/readme-charts/clone-history-dark.svg">',
            '  <source media="(prefers-color-scheme: light)" srcset="docs/readme-charts/clone-history-light.svg">',
            f'  <img alt="OpenConstructionERP git clones: {total:,} since {since}" '
            'src="docs/readme-charts/clone-history-light.svg" width="720">',
            "</picture>",
            END,
        ]
    )
    text = README.read_text(encoding="utf-8")
    head, rest = text.split(START, 1)
    README.write_text(head + block + rest.split(END, 1)[1], encoding="utf-8", newline="")
    print(f"clones chart: {total:,} clones since {since}")


def main() -> None:
    for kind in ("clones", "views"):
        days, total = merge(kind)
        print(f"{kind}: {days} days on record, {total:,} in total")
    today = datetime.now(UTC).date()
    if today >= PUBLISH_FROM:
        publish_clones(today)


if __name__ == "__main__":
    main()
