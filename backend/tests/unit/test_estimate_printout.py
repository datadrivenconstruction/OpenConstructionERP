"""The sealed calculation prints."""

from datetime import UTC, datetime
from types import SimpleNamespace

from app.modules.estimate_archive.service import render_printout


def _seal(label: str) -> SimpleNamespace:
    return SimpleNamespace(label=label, content_hash="0" * 64, sealed_at=datetime(2026, 1, 1, tzinfo=UTC), payload={})


def test_the_printout_renders() -> None:
    assert render_printout(_seal("Main contract")).startswith(b"%PDF")  # type: ignore[arg-type]


def test_a_label_with_angle_brackets_renders() -> None:
    assert render_printout(_seal("Stage <b> & finishes")).startswith(b"%PDF")  # type: ignore[arg-type]
