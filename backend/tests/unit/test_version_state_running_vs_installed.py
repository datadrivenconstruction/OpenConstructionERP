"""About shows the running version beside the installed one; a stale process is flagged."""

from __future__ import annotations

import pytest

from app.core import self_upgrade

SITE = "C:/venv/Lib/site-packages/app/core/self_upgrade.py"
SOURCE = "C:/src/backend/app/core/self_upgrade.py"


@pytest.fixture
def installed(monkeypatch: pytest.MonkeyPatch):
    def set_(value: str) -> None:
        monkeypatch.setattr(self_upgrade, "_installed_version", lambda fallback: value or fallback)

    return set_


def test_a_process_older_than_the_disk_asks_for_a_restart(installed) -> None:
    installed("20.7.0")

    state = self_upgrade.version_state("20.6.2", code_path=SITE)

    assert state == {"running_version": "20.6.2", "installed_version": "20.7.0", "restart_required": True}


def test_matching_versions_need_no_restart(installed) -> None:
    installed("20.7.0")

    assert self_upgrade.version_state("20.7.0", code_path=SITE)["restart_required"] is False


def test_a_source_checkout_never_looks_out_of_date(installed) -> None:
    installed("19.0.0")

    assert self_upgrade.version_state("20.7.0", code_path=SOURCE)["restart_required"] is False


def test_a_missing_dist_reports_empty_installed_and_no_restart(installed) -> None:
    installed("")

    state = self_upgrade.version_state("20.7.0", code_path=SITE)

    assert state["installed_version"] == "" and state["restart_required"] is False
