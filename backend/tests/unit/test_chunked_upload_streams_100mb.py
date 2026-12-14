"""A 100 MB chunked upload is written and assembled without holding it in memory.

Worked example: 13 chunks of 8 MiB arrive one at a time and are assembled into
the final file. The Python heap peak must stay far below the file size, so a
3 GB server survives several large uploads.
"""

from __future__ import annotations

import hashlib
import tracemalloc
import uuid

from app.modules.resumable_uploads import chunk_store

CHUNK = 8 * 1024 * 1024
TOTAL = 100 * 1024 * 1024
LIMIT = 24 * 1024 * 1024


def test_hundred_megabyte_upload_streams_to_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(chunk_store, "_resumable_base_dir", lambda: tmp_path / "chunks")
    session_id = uuid.uuid4()
    block = bytes(range(256)) * (CHUNK // 256)
    expected = hashlib.sha256()
    count = -(-TOTAL // CHUNK)

    tracemalloc.start()
    try:
        for index in range(count):
            size = min(CHUNK, TOTAL - index * CHUNK)
            part = block[:size]
            expected.update(part)
            path = chunk_store.chunk_path(session_id, index)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(part)
            del part
        baseline = tracemalloc.get_traced_memory()[0]
        tracemalloc.reset_peak()
        dest = tmp_path / "assembled.bin"
        written, digest = chunk_store.assemble(session_id, count, dest)
        peak = tracemalloc.get_traced_memory()[1] - baseline
    finally:
        tracemalloc.stop()

    assert written == TOTAL
    assert digest == expected.hexdigest()
    assert dest.stat().st_size == TOTAL
    assert peak < LIMIT, f"assembly peaked at {peak} bytes for a {TOTAL} byte file"
