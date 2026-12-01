"""Widget type registry: what a dashboard widget may be, checked on write.

Pure tests, no database: the registry is a module-level dict and validation is
a function over plain values.
"""

from __future__ import annotations

import pytest
from pydantic import Field

from app.modules.bi_dashboards import widget_registry as wr


def test_every_type_the_frontend_union_ever_offered_is_registered() -> None:
    # Existing rows and the seeded dashboards carry these; refusing one on the
    # next edit would break a dashboard nobody touched.
    for code in ("kpi_card", "line_chart", "bar_chart", "pie", "table", "heatmap", "gauge", "timeline"):
        assert code in wr.WIDGET_TYPES


def test_unknown_type_is_rejected_with_the_allowed_list() -> None:
    with pytest.raises(wr.WidgetValidationError) as exc:
        wr.validate_widget("sparkle", "cpi", {})
    assert exc.value.path == "widget_type"
    assert "kpi_card" in exc.value.allowed
    assert exc.value.as_dict()["error"] == "invalid_widget"


def test_a_type_that_reads_a_kpi_needs_one() -> None:
    with pytest.raises(wr.WidgetValidationError) as exc:
        wr.validate_widget("kpi_card", None, {})
    assert exc.value.path == "kpi_code"


def test_existing_free_config_keys_survive() -> None:
    cfg = wr.validate_widget("kpi_card", "cpi", {"project_id": "p1", "custom_note": "x"})
    assert cfg == {"project_id": "p1", "custom_note": "x"}


@pytest.mark.parametrize("link", ["https://evil.example/x", "//evil.example", "relative/path", "/a\\b"])
def test_drill_link_must_be_an_in_app_route(link: str) -> None:
    with pytest.raises(wr.WidgetValidationError) as exc:
        wr.validate_widget("kpi_card", "cpi", {"drill_link": link})
    assert exc.value.path == "config_json.drill_link"


def test_breakdown_bar_config_is_typed() -> None:
    cfg = wr.validate_widget(
        "breakdown_bar",
        "asbuilt_readiness_pct",
        {"group_key": "by_discipline", "drill_link": "/projects/p/construction-control?tab=asbuilt"},
    )
    assert cfg["max_bars"] == 12
    with pytest.raises(wr.WidgetValidationError) as exc:
        wr.validate_widget("breakdown_bar", "x", {"max_bars": 500})
    assert exc.value.path == "config_json.max_bars"


def test_a_module_can_contribute_a_type(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wr, "WIDGET_TYPES", dict(wr.WIDGET_TYPES))

    class HoldersConfig(wr.BaseWidgetConfig):
        limit: int = Field(default=5, ge=1, le=20)

    wr.register_widget_type("holders_list", label="Holders", config_model=HoldersConfig, source_module="oe_x")
    assert wr.validate_widget("holders_list", "k", {"limit": 3})["limit"] == 3
    listed = {t["code"]: t for t in wr.list_widget_types()}
    assert listed["holders_list"]["source_module"] == "oe_x"
    assert "limit" in listed["holders_list"]["config_schema"]["properties"]


def test_type_codes_are_identifiers() -> None:
    with pytest.raises(ValueError):
        wr.register_widget_type("Bad Code", label="x")


async def test_validation_rules_flag_unknown_type_and_missing_kpi() -> None:
    from app.core.validation.engine import ValidationContext
    from app.modules.bi_dashboards.validators import WidgetKpiDefinedRule, WidgetTypeRegisteredRule

    ctx = ValidationContext(
        data={
            "widgets": [
                {"id": "a", "widget_type": "kpi_card", "kpi_code": "cpi"},
                {"id": "b", "widget_type": "pie_3d", "kpi_code": "gone"},
            ],
            "kpi_codes": ["cpi"],
        },
        metadata={"locale": "en"},
    )
    types = await WidgetTypeRegisteredRule().validate(ctx)
    kpis = await WidgetKpiDefinedRule().validate(ctx)
    assert [r.passed for r in types] == [True, False]
    assert [r.passed for r in kpis] == [True, False]
    assert "pie_3d" in types[1].message and "bi_dashboards." not in types[1].message
    assert "gone" in kpis[1].message and kpis[1].suggestion
