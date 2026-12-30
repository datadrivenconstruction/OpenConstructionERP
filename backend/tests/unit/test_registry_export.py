"""The exported registries are exactly what the code ships, and a difference is told."""

from __future__ import annotations

import asyncio
import importlib
import inspect
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import registry_export
from app.core.currency_registry import CURRENCIES


@pytest.fixture(scope="module")
def export(tmp_path_factory: pytest.TempPathFactory) -> Path:
    target = tmp_path_factory.mktemp("registries")
    registry_export.write(target)
    return target


def test_the_export_is_what_the_code_says(export: Path) -> None:
    assert registry_export.differences(export) == []
    groups = json.loads((export / "index.json").read_text(encoding="utf-8"))["groups"]
    assert {group: about["digest"] for group, about in groups.items()} == registry_export.digests()
    assert {"locales", "tables", "core/country_data", "modules/project_governance"} <= groups.keys()
    # The front server searches them by their bytes.
    assert all(about["files"] == sorted(about["files"], key=str.encode) for about in groups.values())


def test_every_file_is_json_and_listed(export: Path) -> None:
    groups = json.loads((export / "index.json").read_text(encoding="utf-8"))["groups"]
    listed = {name for about in groups.values() for name in about["files"]}
    assert {path.relative_to(export).as_posix() for path in export.rglob("*.json")} == {*listed, "index.json"}
    for name in listed:
        json.loads((export / name).read_text(encoding="utf-8"))


def test_tables_say_what_python_says(export: Path) -> None:
    assert json.loads((export / "tables/currencies.json").read_text(encoding="utf-8")) == CURRENCIES


def test_answers_do_not_depend_on_the_caller() -> None:
    allowed = {"_perm", "_permission", "_user", "_user_id", "_current_user_id", "user_id"}
    for module, names in registry_export.ANSWERS.items():
        router = importlib.import_module(f"app.modules.{module}.router").router
        for name in names:
            (first, *_) = [route for route in router.routes if route.endpoint.__name__ == name]
            assert "GET" in first.methods
            assert not first.dependant.query_params
            assert not first.dependant.path_params
            assert set(inspect.signature(first.endpoint).parameters) <= allowed, f"{module}.{name}"


def test_an_answer_that_waits_is_refused() -> None:
    async def waits() -> None:
        await asyncio.sleep(0)

    with pytest.raises(ValueError, match="waits for something"):
        registry_export._answer(SimpleNamespace(endpoint=waits, path="/waits", response_model=None))


def test_catalogues_say_what_the_store_says(export: Path) -> None:
    from app.modules.permits.catalogue import shipped_catalogues
    from app.modules.project_governance.catalogue import default_catalogue_id_for_country
    from app.modules.project_governance.catalogue_store import default_catalogue_pin

    def table(name: str) -> dict:
        return json.loads((export / f"tables/catalogues/{name}.json").read_text(encoding="utf-8"))

    phases = table("phase_model")["defaults"]
    for country in ("DE", "GB", "US", "FR", "ZZ"):
        assert phases.get(country, phases[""]) == default_catalogue_id_for_country(country)
        pin = default_catalogue_pin("staffing_model", country)
        assert table("staffing_model")["defaults"].get(country) == (pin.catalogue_id if pin else None)
    assert [item["id"] for item in table("permit_type")["items"]] == list(shipped_catalogues())
    assert table("permit_type/de") == shipped_catalogues()["de"].model_dump(mode="json")


def test_a_changed_table_or_file_is_found(export: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patch:
        patch.setitem(registry_export.TABLES, "currencies", dict)
        assert registry_export.differences(export) == ["tables"]
    file = export / "locales" / "de.json"
    before = file.read_bytes()
    file.write_bytes(b"{}")
    assert registry_export.differences(export) == ["locales"]
    file.write_bytes(before)
    assert registry_export.differences(export) == []


def test_an_empty_directory_has_nothing(tmp_path: Path) -> None:
    assert registry_export.differences(tmp_path) == sorted(registry_export.digests())
