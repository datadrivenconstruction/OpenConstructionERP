"""The demo tripwire's leading-keyword scan stays linear and reads comments right."""

from __future__ import annotations

import time

import pytest

from app.core.demo_read_only import classify_statement


@pytest.mark.parametrize(
    ("statement", "kind"),
    [
        ("/* note */ INSERT INTO oe_t (a) VALUES (1)", "INSERT"),
        ("/** starred **/\nDELETE FROM oe_t", "DELETE"),
        ("/**/UPDATE oe_t SET a = 1", "UPDATE"),
        ("/* a * b / c */ -- line\n  TRUNCATE TABLE oe_t", "TRUNCATE"),
        ("/* multi\nline */ SELECT 1", None),
        ("/* never closed INSERT INTO oe_t", None),
    ],
)
def test_comments_before_the_keyword(statement: str, kind: str | None) -> None:
    result = classify_statement(statement)
    # A write behind a comment has no readable target, which the caller refuses.
    assert result == (None if kind is None else (kind, None))


def test_comment_runs_do_not_backtrack_exponentially() -> None:
    # The old lazy-dot pattern took seconds on 22 repetitions and doubled per extra one.
    statement = "/*" + "*//*" * 5000 + "1"
    started = time.perf_counter()
    assert classify_statement(statement) is None
    assert time.perf_counter() - started < 1.0
