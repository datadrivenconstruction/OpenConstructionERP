"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Replace the large text assets of a built frontend dist with xz copies.

Run between ``npm run build`` and ``python -m build --wheel``. The wheel is a
deflate zip, and xz takes roughly another third off minified JS and the locale
chunks, which is what keeps the wheel inside PyPI's project quota. The server
expands every packed asset once at startup (``app.cli_static``), so URLs and
contents are unchanged for the browser.

Root-level files (index.html, sw.js, registerSW.js, manifests) are never
packed: they are entry points and some readers open them without the server.

Usage: python scripts/pack_frontend_dist.py frontend/dist
"""

from __future__ import annotations

import json
import lzma
import re
import sys
from pathlib import Path

PACKED_SUFFIXES = frozenset({".js", ".mjs", ".css", ".json", ".wasm", ".svg"})
MIN_BYTES = 4096
# Preset 6 has an 8 MiB dictionary: no asset is larger, and expanding needs ~9 MiB of RAM.
XZ_PRESET = 6 | lzma.PRESET_EXTREME
# Regional locale chunks (es-MX, pt-BR, zh-HK) are mostly their base language's text,
# so each group is packed as one solid stream; app.cli_static expands every member.
# Its window spans the group (16 MiB for the largest), which is also the RAM to expand it.
SOLID_SUFFIX = ".xzs"
SOLID_MAGIC = b"OEXZS1\n"
_LOCALE_CHUNK = re.compile(r"^i18n-(?P<lang>[a-z]{2,3})(?:-(?P<region>[A-Z]{2}))?-[A-Za-z0-9_-]{8}\.js$")


def pack(dist: Path) -> tuple[int, int, int]:
    """Pack every eligible asset under ``dist`` in place.

    Returns:
        (files packed, bytes before, bytes after).
    """
    count = before = after = 0
    grouped: set[Path] = set()
    for members in _locale_groups(dist):
        raws = [m.read_bytes() for m in members]
        packed = _pack_solid([m.name for m in members], raws)
        members[0].with_name(members[0].name + SOLID_SUFFIX).write_bytes(packed)
        for m in members:
            m.unlink()
        grouped.update(members)
        count += len(members)
        before += sum(len(r) for r in raws)
        after += len(packed)
    for path in sorted(dist.rglob("*")):
        if path in grouped or not path.is_file() or path.parent == dist or path.suffix not in PACKED_SUFFIXES:
            continue
        raw = path.read_bytes()
        if len(raw) < MIN_BYTES:
            continue
        packed = lzma.compress(raw, preset=XZ_PRESET)
        path.with_name(path.name + ".xz").write_bytes(packed)
        path.unlink()
        count += 1
        before += len(raw)
        after += len(packed)
    return count, before, after


def _locale_groups(dist: Path) -> list[list[Path]]:
    """Base locale chunk first, then its regional chunks, for every base that has at least one."""
    bases: dict[tuple[Path, str], Path] = {}
    regions: dict[tuple[Path, str], list[Path]] = {}
    for path in sorted(dist.rglob("i18n-*.js")):
        m = _LOCALE_CHUNK.match(path.name)
        if not m or path.parent == dist:
            continue
        key = (path.parent, m["lang"])
        if m["region"]:
            regions.setdefault(key, []).append(path)
        else:
            bases[key] = path
    return [[bases[key], *paths] for key, paths in sorted(regions.items()) if key in bases]


def _pack_solid(names: list[str], raws: list[bytes]) -> bytes:
    """``SOLID_MAGIC``, a JSON line of [name, size] pairs, then one xz stream of the members in order."""
    total = sum(len(r) for r in raws)
    # The window must span the whole group so each region still sees its base.
    dict_size = max(8 << 20, 1 << (total - 1).bit_length())
    filters = [{"id": lzma.FILTER_LZMA2, "preset": XZ_PRESET, "dict_size": min(dict_size, 64 << 20)}]
    header = json.dumps([[n, len(r)] for n, r in zip(names, raws, strict=True)]).encode() + b"\n"
    return SOLID_MAGIC + header + lzma.compress(b"".join(raws), format=lzma.FORMAT_XZ, filters=filters)


def main() -> int:
    if len(sys.argv) != 2 or not (Path(sys.argv[1]) / "index.html").is_file():
        print("usage: pack_frontend_dist.py <built dist dir with index.html>", file=sys.stderr)
        return 2
    count, before, after = pack(Path(sys.argv[1]))
    print(f"packed {count} assets: {before / 1048576:.1f} MiB -> {after / 1048576:.1f} MiB xz")
    return 0


if __name__ == "__main__":
    sys.exit(main())
