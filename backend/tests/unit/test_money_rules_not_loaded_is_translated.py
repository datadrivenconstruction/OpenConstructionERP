"""A rule gate whose rule set is not registered answers 503 in the caller's language."""

import pytest
from fastapi import HTTPException

from app.core.i18n import set_locale, t
from app.core.validation.money_rules import enforce_money_rules, enforce_rule_set


@pytest.mark.asyncio
async def test_money_gate_503_is_translated() -> None:
    set_locale("de")
    try:
        with pytest.raises(HTTPException) as caught:
            await enforce_money_rules("no_such_rule_set_x", {}, target_type="x", target_id="1")
    finally:
        set_locale("en")
    assert caught.value.status_code == 503
    assert caught.value.detail == t(
        "api_errors.validation_rules_not_loaded", locale="de", rule_set="no_such_rule_set_x"
    )
    assert "no_such_rule_set_x" in caught.value.detail
    assert caught.value.detail != t(
        "api_errors.validation_rules_not_loaded", locale="en", rule_set="no_such_rule_set_x"
    )


@pytest.mark.asyncio
async def test_rule_set_gate_503_is_translated() -> None:
    with pytest.raises(HTTPException) as caught:
        await enforce_rule_set({}, rule_set="no_such_rule_set_y", target_type="x", target_id="1", error_code="e")
    assert caught.value.status_code == 503
    assert caught.value.detail == t(
        "api_errors.validation_rules_not_loaded", locale="en", rule_set="no_such_rule_set_y"
    )
