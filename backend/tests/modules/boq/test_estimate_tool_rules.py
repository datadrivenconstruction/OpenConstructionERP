"""The estimate-tool and price-round rules are in the registry and answer in words."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core.validation.engine import ValidationContext, rule_registry
from app.modules.boq.validators import LayoutIsSound, TradeTemplateIsSound
from app.modules.tendering.validators import (
    ExcerptsStayInScope,
    ReminderPackageIsRemindable,
    SectionAwardIsConsistent,
)

REGISTERED = [
    "boq.pricing_mode.consistent",
    "boq.trade_template.sound",
    "boq.layout.sound",
    "tendering.reminder.remindable",
    "tendering.excerpt.consistent",
    "tendering.section_award.consistent",
]


def test_every_rule_is_in_the_registry() -> None:
    import app.modules.boq.validators  # noqa: F401
    import app.modules.tendering.validators as tv

    tv.register_tendering_validation_rules()
    missing = [rule_id for rule_id in REGISTERED if rule_registry.get_rule(rule_id) is None]
    assert not missing


@pytest.mark.asyncio
async def test_a_template_without_sections_is_reported() -> None:
    template = SimpleNamespace(id="t1", sections=[])
    results = await TradeTemplateIsSound().validate(ValidationContext(data={"template": template}))
    assert results and "t1" in results[0].message and "no sections" in results[0].message


@pytest.mark.asyncio
async def test_a_layout_without_name_or_columns_is_reported() -> None:
    results = await LayoutIsSound().validate(ValidationContext(data={"name": " ", "columns": []}))
    assert {r.details["check"] for r in results} == {"boq.layout.name_present", "boq.layout.has_columns"}


@pytest.mark.asyncio
async def test_a_package_without_a_deadline_or_emails_cannot_be_reminded() -> None:
    package = SimpleNamespace(deadline=None, metadata_={})
    results = await ReminderPackageIsRemindable().validate(
        ValidationContext(data={"package": package, "recipients": [{"email": ""}]})
    )
    assert {r.details["check"] for r in results} == {
        "tendering.reminder.package_has_deadline",
        "tendering.reminder.recipients_have_email",
    }
    assert all("deadline" in r.message or "email" in r.message for r in results)


@pytest.mark.asyncio
async def test_an_excerpt_outside_the_package_or_project_is_reported() -> None:
    entries = [{"document_id": "d1", "page": 1, "label": "", "position_ids": ["p1", "p9"]}]
    results = await ExcerptsStayInScope().validate(
        ValidationContext(data={"entries": entries, "scope_ids": ["p1"], "known_document_ids": []})
    )
    assert {r.details["check"] for r in results} == {
        "tendering.excerpt.lines_in_scope",
        "tendering.excerpt.document_present",
    }


@pytest.mark.asyncio
async def test_a_section_award_to_a_bid_that_prices_nothing_is_reported() -> None:
    awards = [
        {"section_id": "s1", "section_in_package": True, "bid_in_package": True, "section_lines": 4, "priced_lines": 0},
        {"section_id": "s2", "section_in_package": True, "bid_in_package": True, "section_lines": 4, "priced_lines": 2},
    ]
    results = await SectionAwardIsConsistent().validate(ValidationContext(data={"awards": awards}))
    assert [r.details["check"] for r in results] == ["tendering.section_award.bid_prices_section"]
    assert results[0].element_ref == "s1"
