"""The tender checks word their findings in the caller's language."""

from __future__ import annotations

import json
from pathlib import Path
from string import Formatter

from app.core.validation.engine import ValidationContext
from app.core.validation.messages import MessageBundle
from app.modules.tendering import validators
from app.modules.tendering.validators import PlanEveryTradePackaged

_MESSAGES = Path(validators.__file__).parents[2] / "core" / "validation" / "messages"


async def test_the_plan_warning_is_german_and_names_the_section() -> None:
    data = {"sections": [{"section_id": "s", "ordinal": "03", "description": "Masonry", "state": "unpackaged"}]}

    [result] = await PlanEveryTradePackaged().validate(ValidationContext(data=data, metadata={"locale": "de"}))

    assert "03 Masonry" in result.message
    assert "is in no tender package" not in result.message
    assert result.suggestion and "Split the bill" not in result.suggestion


def _placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in Formatter().parse(text) if name}


def test_every_tender_message_is_in_every_catalogue_with_the_same_placeholders() -> None:
    english = json.loads((_MESSAGES / "en.json").read_text(encoding="utf-8"))
    groups = ["award", "tender", *(g for g in english if g.startswith("tendering_"))]
    keys = [f"{g}.{rule}.{leaf}" for g in groups for rule, leaves in english[g].items() for leaf in leaves]
    keys = [k for k in keys if not k.startswith("tender.recipient_outside_radius.")]
    assert len(keys) == 62

    bundle = MessageBundle(_MESSAGES)
    bundle.load()
    catalogues = bundle._loaded  # noqa: SLF001
    assert len(catalogues) == len(list(_MESSAGES.glob("*.json")))
    for locale, messages in catalogues.items():
        for key in keys:
            assert key in messages, f"{locale}: {key}"
            assert _placeholders(messages[key]) == _placeholders(catalogues["en"][key]), f"{locale}: {key}"
            if locale != "en":
                assert messages[key] != catalogues["en"][key], f"{locale}: {key} is an English copy"
