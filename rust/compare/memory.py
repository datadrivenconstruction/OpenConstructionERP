"""What holds the memory of oe-server: the same load on servers started with different settings."""

from __future__ import annotations

import asyncio
import os
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any

import httpx

VARIANTS: dict[str, dict[str, str]] = {
    "as it is": {},
    "two connections": {"OE_RUST_DB_POOL": "2"},
    "one arena": {"MALLOC_ARENA_MAX": "1"},
    "two arenas": {"MALLOC_ARENA_MAX": "2"},
    "fixed mmap threshold": {"MALLOC_MMAP_THRESHOLD_": "262144", "MALLOC_TRIM_THRESHOLD_": "262144"},
    "both": {"MALLOC_ARENA_MAX": "2", "MALLOC_MMAP_THRESHOLD_": "262144", "MALLOC_TRIM_THRESHOLD_": "262144"},
}


def status(pid: int) -> dict[str, float]:
    text = Path(f"/proc/{pid}/status").read_text()
    kb = dict(re.findall(r"^(VmRSS|VmHWM|RssAnon|RssFile):\s+(\d+) kB", text, re.MULTILINE))
    return {name: round(int(value) / 1024, 1) for name, value in kb.items()}


def parts(pid: int) -> dict[str, float]:
    """Resident MB by kind of mapping."""
    found: Counter[str] = Counter()
    kind = ""
    for line in Path(f"/proc/{pid}/smaps").read_text().splitlines():
        if head := re.match(r"([0-9a-f]+)-([0-9a-f]+) (\S+) \S+ \S+ \S+\s*(.*)", line):
            start, name = int(head[1], 16), head[4]
            arena = start % (64 << 20) == 0
            kind = "main heap" if name == "[heap]" else "file" if name else "arena" if arena else "other anonymous"
        elif line.startswith("Rss:"):
            found[kind] += int(line.split()[1])
    return {name: round(kb / 1024, 1) for name, kb in found.items()}


async def measure(start: Any, args: Any, on: str, paths: list[str], large: list[str], headers: dict[str, str]) -> None:
    for name, env in VARIANTS.items():
        os.environ.update(env)
        process, base = await start(args.server, args.python, on)
        for key in env:
            del os.environ[key]
        pid = process.pid

        def show(what: str, pid: int = pid, name: str = name) -> None:
            print(f"MEMORY {name:22} {what:44} {status(pid)} {parts(pid)}", flush=True)
            Path(f"/proc/{pid}/clear_refs").write_text("5")

        async with httpx.AsyncClient(base_url=base, timeout=60) as rust:

            async def together(path: str, times: int, client: httpx.AsyncClient = rust) -> float:
                begun = time.perf_counter()
                for _ in range(times):
                    answers = await asyncio.gather(*(client.get(path, headers=headers) for _ in range(16)))
                    if any(answer.status_code >= 500 for answer in answers):
                        raise RuntimeError(path)
                return round((time.perf_counter() - begun) * 1000 / times)

            show("start")
            for path in paths:
                await together(path, 2)
            show(f"{len(paths)} small routes")
            await asyncio.sleep(12)
            show("12 s later")
            for path in large:
                answer = await rust.get(path, headers=headers)
                show(f"one {path[-14:]} {len(answer.content) >> 10} KB")
            for path in large:
                show(f"16 at once {path[-14:]} {await together(path, 3)} ms")
            await asyncio.sleep(12)
            show("12 s later")
            if not env:
                await asyncio.sleep(330)
                show("connections closed")
                await asyncio.sleep(12)
                show("12 s later")
        process.kill()
