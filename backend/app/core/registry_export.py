# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The data this server ships in its code, as files for the Rust front server.

    python -m app.core.registry_export DIR           # write them, part of a build
    python -m app.core.registry_export DIR --check   # fail when DIR is not what the code says

Exported are the JSON files below ``app/core`` and ``app/modules``, the locale files, and tables that
are Python code (``TABLES``). A group is what one digest covers: ``locales``, ``tables`` or the first
two parts of a path, such as ``modules/contracts``. The running server states its digests in the
permission export. The front server uses a group only when both digests are equal.

What depends on the installation, such as the active pack, is no registry and does not belong here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from collections.abc import Callable, Iterator
from itertools import groupby
from pathlib import Path
from typing import Any

FORMAT = 1
INDEX = "index.json"
APP = Path(__file__).resolve().parents[1]


def _currencies() -> dict[str, Any]:
    from app.core.currency_registry import CURRENCIES

    return CURRENCIES


#: Name of the file and what makes its content.
TABLES: dict[str, Callable[[], Any]] = {
    "currencies": _currencies,
}


def _json_files(root: Path) -> Iterator[Path]:
    for folder, _, names in os.walk(root):
        yield from (Path(folder, name) for name in names if name.endswith(".json"))


def content() -> Iterator[tuple[str, str, bytes]]:
    """Group, name and bytes of every exported file, in the order of the names in their group."""
    from app.core.i18n import LOCALES_DIR

    files = [("locales", f"locales/{path.name}", path) for path in LOCALES_DIR.glob("*.json")]
    for area in ("core", "modules"):
        for path in _json_files(APP / area):
            name = path.relative_to(APP).as_posix()
            if name.count("/") > 1:
                files.append(("/".join(name.split("/")[:2]), name, path))
    for group, name, path in sorted(files):
        # A checkout on Windows may have other line ends than the build.
        yield group, name, path.read_bytes().replace(b"\r\n", b"\n")
    for table, make in sorted(TABLES.items()):
        yield "tables", f"tables/{table}.json", json.dumps(make(), ensure_ascii=False).encode()


def _index(files: Iterator[tuple[str, str, bytes]], keep: Callable[[str, bytes], None]) -> dict[str, Any]:
    groups = {}
    for group, members in groupby(files, key=lambda file: file[0]):
        digest, names = hashlib.sha256(), []
        for _, name, data in members:
            digest.update(f"{name}\0{len(data)}\0".encode() + data)
            names.append(name)
            keep(name, data)
        groups[group] = {"digest": digest.hexdigest()[:32], "files": names}
    return {"format": FORMAT, "groups": groups}


def index() -> dict[str, Any]:
    """What the export of this code lists."""
    return _index(content(), lambda _name, _data: None)


def digests() -> dict[str, str]:
    """The digest of every group, as the running server states them."""
    return {group: about["digest"] for group, about in index()["groups"].items()}


def write(target: Path) -> dict[str, Any]:
    """Write the export. The index goes first and comes last: without it nobody reads the files."""

    def keep(name: str, data: bytes) -> None:
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    (target / INDEX).unlink(missing_ok=True)
    for area in ("core", "locales", "modules", "tables"):
        shutil.rmtree(target / area, ignore_errors=True)
    listed = _index(content(), keep)
    tmp = target / f"{INDEX}.tmp"
    tmp.write_text(json.dumps(listed), encoding="utf-8")
    tmp.replace(target / INDEX)
    return listed


def differences(target: Path) -> list[str]:
    """The groups in which ``target`` is not what the code says, by its index and by its files."""

    def written() -> Iterator[tuple[str, str, bytes]]:
        for group, about in stated.items():
            for name in about["files"]:
                path = target / name
                yield group, name, path.read_bytes() if path.is_file() else b""

    ours = index()["groups"]
    try:
        stated = json.loads((target / INDEX).read_text(encoding="utf-8"))["groups"]
    except (OSError, ValueError, KeyError):
        return sorted(ours)
    theirs = _index(written(), lambda _name, _data: None)["groups"]
    return sorted(
        group for group in {*ours, *stated} if not ours.get(group) == stated.get(group) == theirs.get(group)
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Export the data in the code for the Rust front server.")
    parser.add_argument("target", type=Path)
    parser.add_argument("--check", action="store_true", help="change nothing, fail on a difference")
    args = parser.parse_args()
    if args.check:
        wrong = differences(args.target)
        print(f"not what the code says: {', '.join(wrong)}" if wrong else "as the code says")
        return 1 if wrong else 0
    listed = write(args.target)
    print(f"{sum(len(group['files']) for group in listed['groups'].values())} files in {args.target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
