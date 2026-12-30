"""The head a fresh boot stamps is the one health compares with, parsed once."""

from __future__ import annotations

import inspect
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.script import ScriptDirectory

from app import main
from app.core import alembic_version_table

_INI = Path(main.__file__).resolve().parent.parent / "alembic.ini"


@pytest.fixture
def parses(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count the parses of the tree, starting with nothing remembered."""
    monkeypatch.setattr(main, "_ALEMBIC_HEAD_CACHE", None)
    seen: list[int] = []
    real = ScriptDirectory.from_config.__func__

    def counted(cls: type, config: object) -> ScriptDirectory:
        seen.append(1)
        return real(cls, config)

    monkeypatch.setattr(ScriptDirectory, "from_config", classmethod(counted))
    return seen


def test_a_fresh_stamp_answers_health_without_a_second_parse(
    parses: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert alembic_version_table._alembic_ini() == _INI
    with sa.create_engine("sqlite://").connect() as conn:
        stamped = alembic_version_table.stamp_head_if_unstamped(conn)
    assert stamped
    main._remember_stamped_head(_INI, stamped)
    assert main._expected_alembic_head(_INI) == stamped
    assert len(parses) == 1

    monkeypatch.setattr(main, "_ALEMBIC_HEAD_CACHE", None)
    assert main._expected_alembic_head(_INI) == stamped, "the tree itself names the same head"


def test_a_forked_tree_is_not_remembered(parses: list[int]) -> None:
    main._remember_stamped_head(_INI, "r_fork_a, r_fork_b")
    assert main._ALEMBIC_HEAD_CACHE is None


def test_two_early_probes_share_one_parse(parses: list[int]) -> None:
    with ThreadPoolExecutor(2) as pool:
        heads = set(pool.map(main._expected_alembic_head, [_INI, _INI]))
    assert len(heads) == 1
    assert len(parses) == 1


def test_health_parses_off_the_event_loop_and_the_boot_remembers() -> None:
    source = inspect.getsource(main.create_app)
    assert "await asyncio.to_thread(_expected_alembic_head, _ini)" in source
    assert "_remember_stamped_head(" in source
