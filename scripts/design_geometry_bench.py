#!/usr/bin/env python3
"""Geometry benchmark for design revisions: fixtures, runner and ledger.

    py scripts/design_geometry_bench.py fixture   # needs the backend venv and its DB (the one the app runs on)
    py scripts/design_geometry_bench.py run       # needs backend + vite dev server up; appends to the ledger
    py scripts/design_geometry_bench.py ingest DIR  # ledger lines from an existing results dir

Three revisions (small / medium / large GLB) are built deterministically: tessellated boxes on a grid, no RNG, so
the GLB sha256 is the same on every machine. Files are cached under ``.bench-cache/design-geometry`` (gitignored).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import platform
import shutil
import struct
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".bench-cache" / "design-geometry"
LEDGER = ROOT / "docs" / "perf" / "design_geometry_bench.jsonl"
SIZES = ("small", "medium", "large")
# (elements, subdivisions per box face): large lands near 50 MB
PROFILES = {"small": (300, 1), "medium": (1200, 4), "large": (2400, 8)}
METRICS = (
    "ttff_cold_ms",
    "ttff_warm_ms",
    "orbit_fps",
    "js_heap_mb",
    "glb_bytes_transferred",
    "edit_p50_ms",
    "edit_p95_ms",
    "edit_samples",
    *(
        f"stage_{k}_{q}_ms"
        for k in ("debounce", "brief", "worker", "url", "mount", "load", "frame")
        for q in ("p50", "p95")
    ),
)
_NS = uuid.UUID("5b1d9a40-3c1e-4c53-8d0e-0b6f2a7c9d11")


# ---------------------------------------------------------------- GLB


def _box(cx: float, cy: float, cz: float, sx: float, sy: float, sz: float, k: int):
    """Positions, normals and uint32 indices of an axis-aligned box, every face split into k*k quads."""
    pos: list[float] = []
    nor: list[float] = []
    idx: list[int] = []
    faces = (  # normal, u axis, v axis
        ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
        ((-1, 0, 0), (0, 0, 1), (0, 1, 0)),
        ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
        ((0, -1, 0), (1, 0, 0), (0, 0, 1)),
        ((0, 0, 1), (1, 0, 0), (0, 1, 0)),
        ((0, 0, -1), (0, 1, 0), (1, 0, 0)),
    )
    half = (sx / 2, sy / 2, sz / 2)
    for n, u, v in faces:
        base = len(pos) // 3
        for j in range(k + 1):
            for i in range(k + 1):
                a, b = (i / k) * 2 - 1, (j / k) * 2 - 1
                pos += [cx + (n[d] + u[d] * a + v[d] * b) * half[d] for d in range(3)]
                nor += [float(c) for c in n]
        for j in range(k):
            for i in range(k):
                p = base + j * (k + 1) + i
                idx += [p, p + 1, p + k + 2, p, p + k + 2, p + k + 1]
    return pos, nor, idx


def element_key(i: int) -> str:
    return f"bench-{i:05d}"


def build_glb(elements: int, k: int) -> bytes:
    side = int(elements**0.5) + 1
    blob = bytearray()
    views, accessors, meshes, nodes = [], [], [], []

    def add(data: bytes, comp: int, kind: str, count: int, target: int, extra: dict) -> int:
        while len(blob) % 4:
            blob.append(0)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
        blob.extend(data)
        accessors.append({"bufferView": len(views) - 1, "componentType": comp, "count": count, "type": kind, **extra})
        return len(accessors) - 1

    for i in range(elements):
        x, z = (i % side) * 4.0, (i // side) * 4.0
        storey = (i * 7) % 5  # deterministic height spread
        p, n, ix = _box(x, storey * 3.2 + 1.5, z, 3.0 + (i % 3) * 0.2, 3.0, 3.0 + (i % 4) * 0.1, k)
        cnt = len(p) // 3
        lo = [min(p[d::3]) for d in range(3)]
        hi = [max(p[d::3]) for d in range(3)]
        pa = add(struct.pack(f"<{len(p)}f", *p), 5126, "VEC3", cnt, 34962, {"min": lo, "max": hi})
        na = add(struct.pack(f"<{len(n)}f", *n), 5126, "VEC3", cnt, 34962, {})
        ia = add(struct.pack(f"<{len(ix)}I", *ix), 5125, "SCALAR", len(ix), 34963, {})
        meshes.append({"primitives": [{"attributes": {"POSITION": pa, "NORMAL": na}, "indices": ia}]})
        nodes.append({"name": element_key(i), "mesh": i})
    while len(blob) % 4:
        blob.append(0)
    doc = {
        "asset": {"version": "2.0", "generator": "design_geometry_bench"},
        "scene": 0,
        "scenes": [{"nodes": list(range(elements))}],
        "nodes": nodes,
        "meshes": meshes,
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
    }
    js = json.dumps(doc, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    total = 12 + 8 + len(js) + 8 + len(blob)
    return b"".join(
        [
            struct.pack("<III", 0x46546C67, 2, total),
            struct.pack("<II", len(js), 0x4E4F534A),
            js,
            struct.pack("<II", len(blob), 0x004E4942),
            bytes(blob),
        ]
    )


def glb_for(size: str) -> Path:
    path = CACHE / f"{size}.glb"
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        elements, k = PROFILES[size]
        path.write_bytes(build_glb(elements, k))
    return path


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- fixture (DB)


async def _make_fixture(size: str) -> dict:
    from sqlalchemy import select

    from app.database import async_session_factory
    from app.modules.bim_hub import file_storage
    from app.modules.bim_hub.models import BIMModel
    from app.modules.bim_hub.schemas import BIMElementCreate, BIMModelCreate
    from app.modules.bim_hub.service import BIMHubService
    from app.modules.design import imported
    from app.modules.design.models import DesignRevision
    from app.modules.design.seed import DEPTH_LEVEL, _seed_brief
    from app.modules.projects.models import Project
    from app.modules.users.models import User

    glb = glb_for(size)
    elements, _ = PROFILES[size]
    # neutral name + explicit building type: the size word must not steer the brief's use category
    name = f"bench-geo-c{SIZES.index(size) + 1}"
    async with async_session_factory() as session:
        email = os.environ.get("OE_TEST_DEMO_EMAIL", "demo@openconstructionerp.com").lower()
        owner = (await session.execute(select(User).where(User.email == email))).scalars().first()
        if owner is None:
            raise SystemExit(f"user {email} not found: start the backend once so the demo data exists")
        project = (await session.execute(select(Project).where(Project.name == name))).scalars().first()
        if project is None:
            project = Project(
                id=uuid.uuid5(_NS, name),
                name=name,
                owner_id=owner.id,
                country_code="DE",
                currency="EUR",
                locale="en",
                metadata_={"storeys": 4, "building_type": "retail"},
            )
            session.add(project)
            await session.flush()
        await _seed_brief(session, project, owner.id)
        rev = (
            (await session.execute(select(DesignRevision).where(DesignRevision.project_id == project.id)))
            .scalars()
            .first()
        )
        if rev is None:
            service = BIMHubService(session)
            model = await service.create_model(
                BIMModelCreate(
                    project_id=project.id, name=f"bench-{size}", model_format="glb", version="1", status="processing"
                ),
                user_id=str(owner.id),
            )
            upload = glb.with_name(f"_upload_{size}.glb")  # the storage call moves its source
            shutil.copyfile(glb, upload)
            await file_storage.save_geometry_from_path(project.id, model.id, ".glb", upload)
            rows = [
                BIMElementCreate(
                    stable_id=element_key(i),
                    mesh_ref=element_key(i),
                    name=element_key(i),
                    element_type="IfcWall",
                    storey=f"L{(i * 7) % 5}",
                    discipline="architectural",
                )
                for i in range(elements)
            ]
            await service.bulk_import_elements(model.id, rows)
            stored = await session.get(BIMModel, model.id)
            stored.status = "ready"
            await session.flush()
            rev = await imported.wrap(session, stored, user_id=owner.id, depth_level=DEPTH_LEVEL)
        await session.commit()
        return {
            "size": size,
            "project_id": str(project.id),
            "project_name": name,
            "revision_id": str(rev.id),
            "model_id": str(rev.bim_model_id),
            "elements": elements,
            "glb_bytes": glb.stat().st_size,
            "glb_sha256": sha256_of(glb),
        }


def cmd_fixture(args: argparse.Namespace) -> int:
    sys.path.insert(0, str(ROOT / "backend"))

    async def all_sizes() -> dict:  # one loop: the DB engine pool is bound to it
        return {size: await _make_fixture(size) for size in SIZES}

    out = asyncio.run(all_sizes())
    for size, fx in out.items():
        print(f"{size}: {fx['glb_bytes']} bytes sha256={fx['glb_sha256'][:12]} revision={fx['revision_id']}")
    CACHE.mkdir(parents=True, exist_ok=True)
    (CACHE / "fixtures.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    return 0


# ---------------------------------------------------------------- results -> ledger


def parse_results(results_dir: Path, fixtures: dict) -> list[dict]:
    """One record per ``<size>.json`` the spec wrote; a missing or non-numeric metric is a hard error."""
    rows = []
    for size in SIZES:
        f = results_dir / f"{size}.json"
        if not f.exists():
            continue
        raw = json.loads(f.read_text(encoding="utf-8"))
        metrics = raw.get("metrics", raw)
        missing = [
            m for m in METRICS if not isinstance(metrics.get(m), (int, float)) or isinstance(metrics.get(m), bool)
        ]
        if missing:
            raise ValueError(f"{f.name}: missing or non-numeric metrics {missing}")
        fx = fixtures.get(size, {})
        rows.append(
            {
                "model": {
                    k: fx.get(k) for k in ("size", "project_id", "revision_id", "glb_sha256", "glb_bytes", "elements")
                },
                "metrics": {m: round(float(metrics[m]), 2) for m in METRICS},
            }
        )
    return rows


def _git(*a: str) -> str:
    try:
        return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def machine_info(browser: str = "") -> dict:
    ram = None
    try:
        import psutil  # type: ignore

        ram = round(psutil.virtual_memory().total / 2**30, 1)
    except ImportError:
        pass
    return {
        "os": platform.platform(),
        "cpu": platform.processor() or platform.machine(),
        "cores": os.cpu_count(),
        "ram_gb": ram,
        "python": platform.python_version(),
        "browser": browser,
    }


def ledger_lines(rows: list[dict], *, commit: str, dirty: bool, machine: dict, ts: str | None = None) -> list[str]:
    ts = ts or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [
        json.dumps(
            {"ts": ts, "commit": commit, "dirty": dirty, "machine": machine, **r}, sort_keys=True, separators=(",", ":")
        )
        for r in rows
    ]


def append_ledger(lines: list[str], path: Path = LEDGER) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        for line in lines:
            f.write(line + "\n")


def _ingest(results: Path, ledger: Path) -> int:
    fixtures = (
        json.loads((CACHE / "fixtures.json").read_text(encoding="utf-8")) if (CACHE / "fixtures.json").exists() else {}
    )
    rows = parse_results(results, fixtures)
    if not rows:
        print("no results found in", results)
        return 1
    browser = (
        (results / "browser.txt").read_text(encoding="utf-8").strip() if (results / "browser.txt").exists() else ""
    )
    lines = ledger_lines(
        rows, commit=_git("rev-parse", "HEAD"), dirty=bool(_git("status", "--porcelain")), machine=machine_info(browser)
    )
    append_ledger(lines, ledger)
    print(f"appended {len(lines)} line(s) to {ledger}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    fx = CACHE / "fixtures.json"
    if not fx.exists():
        print("run `fixture` first", file=sys.stderr)
        return 2
    out = CACHE / "results"
    for old in out.glob("*") if out.exists() else []:
        old.unlink()
    out.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "BENCH_FIXTURES": str(fx), "BENCH_OUT": str(out)}
    if args.base_url:
        env["OE_TEST_BASE_URL"] = args.base_url
    cmd = "npx.cmd" if os.name == "nt" else "npx"
    rc = subprocess.run(
        [cmd, "playwright", "test", "-c", "playwright.design-bench.config.ts"], cwd=ROOT / "frontend", env=env
    ).returncode
    if rc != 0:
        print("bench spec failed; ledger untouched", file=sys.stderr)
        return rc
    return _ingest(out, Path(args.ledger))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fixture")
    r = sub.add_parser("run")
    r.add_argument("--base-url", default="")
    r.add_argument("--ledger", default=str(LEDGER))
    i = sub.add_parser("ingest")
    i.add_argument("dir")
    i.add_argument("--ledger", default=str(LEDGER))
    a = ap.parse_args(argv)
    if a.cmd == "fixture":
        return cmd_fixture(a)
    if a.cmd == "run":
        return cmd_run(a)
    return _ingest(Path(a.dir), Path(a.ledger))


if __name__ == "__main__":
    sys.exit(main())
