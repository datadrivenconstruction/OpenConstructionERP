# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Several named sales taxes on one document, each on the pre-tax amount, each rounded on its own.

A component is ``{"code": str, "label": str, "rate": str}``. Which taxes a market charges is data
(the tax registry and ``core/country_data/tax_component_labels.json``); this module only does the
arithmetic. A document with fewer than two components is a single-rate document and keeps its own
single-rate arithmetic, so nothing changes for it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator

MAX_COMPONENTS = 6
_HUNDRED = Decimal("100")
_LABELS_PATH = Path(__file__).resolve().parent / "country_data" / "tax_component_labels.json"

EINVOICE_REFUSAL = (
    "This invoice charges several sales taxes ({taxes}). The electronic invoice format carries one "
    "VAT per line and cannot state them separately, so no file was created. Send the PDF invoice, "
    "or bill with a single tax rate."
)


class TaxComponentIn(BaseModel):
    """One named tax as a request carries it."""

    code: str = Field(default="", max_length=20)
    label: str = Field(default="", max_length=30)
    rate: str = Field(pattern=r"^\d{1,3}(\.\d{1,4})?$")

    @field_validator("label", "code")
    @classmethod
    def _trim(cls, v: str) -> str:
        return v.strip()

    @field_validator("rate")
    @classmethod
    def _within_hundred(cls, v: str) -> str:
        if Decimal(v) > _HUNDRED:
            raise ValueError("a tax rate cannot exceed 100%")
        return v


def check_components(components: Sequence[TaxComponentIn]) -> None:
    """Refuse a list the document could not print: unnamed or repeated taxes, or too many.

    Raises:
        ValueError: With the reason, ready for a Pydantic validator.
    """
    if len(components) > MAX_COMPONENTS:
        raise ValueError(f"a document takes at most {MAX_COMPONENTS} taxes")
    if len(components) < 2:
        return
    labels = [c.label.casefold() for c in components]
    if not all(labels):
        raise ValueError("name every tax when a document charges more than one")
    if len(set(labels)) != len(labels):
        raise ValueError("each tax needs its own name")


def rate_of(value: Any) -> Decimal:
    """A rate as an exact decimal, zero when blank or unreadable."""
    try:
        rate = Decimal(str(value).strip())
    except InvalidOperation:
        return Decimal(0)
    return rate if rate.is_finite() else Decimal(0)


def rate_text(value: Any) -> str:
    """A rate without padded zeros: ``5.0`` reads ``5``, ``9.9750`` reads ``9.975``."""
    return format(rate_of(value).normalize(), "f")


def normalise(components: Iterable[Mapping[str, Any]] | None) -> list[dict[str, str]]:
    """Components in the one stored shape."""
    return [
        {"code": str(c.get("code") or ""), "label": str(c.get("label") or ""), "rate": rate_text(c.get("rate"))}
        for c in components or []
    ]


def is_multi(components: Sequence[Any] | None) -> bool:
    """Whether a document charges several taxes. One tax is the ordinary single-rate document."""
    return isinstance(components, (list, tuple)) and len(components) > 1


def combined_rate(components: Iterable[Mapping[str, Any]]) -> Decimal:
    """The rates added up. For information only: the tax is never computed from it."""
    return sum((rate_of(c.get("rate")) for c in components), Decimal(0))


def combined_label(components: Iterable[Mapping[str, Any]]) -> str:
    """``GST + QST``."""
    return " + ".join(str(c.get("label") or "") for c in components)


def charge(
    base: Decimal, components: Iterable[Mapping[str, Any]], rounding: Callable[[Decimal], Decimal]
) -> list[dict[str, Any]]:
    """Each tax on ``base``, rounded separately: ``{code, label, rate, tax}`` with ``tax`` a Decimal."""
    return [{**c, "tax": rounding(base * rate_of(c["rate"]) / _HUNDRED)} for c in normalise(components)]


def einvoice_refusal(components: Sequence[Mapping[str, Any]] | None) -> str | None:
    """Why a document cannot become an electronic invoice, ``None`` when it can."""
    if not is_multi(components):
        return None
    assert components is not None
    return EINVOICE_REFUSAL.format(taxes=combined_label(components))


@lru_cache(maxsize=1)
def _labels() -> dict[str, dict[str, dict[str, Any]]]:
    with _LABELS_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)["countries"]


def countries_with_components() -> frozenset[str]:
    """Countries whose data says their registered taxes print one by one."""
    return frozenset(_labels())


def _names(country: str, tax_code: str) -> dict[str, str]:
    return _labels().get((country or "").upper(), {}).get(tax_code, {}).get("labels", {})


def charged_on_works(country: str, tax_code: str) -> bool:
    """Whether the customer of construction work is charged this tax, as the country data states it."""
    return not _labels().get((country or "").upper(), {}).get(tax_code, {}).get("not_on_works")


def label_for(country: str, tax_code: str, locale: str | None, fallback: str = "") -> str:
    """The short name a document prints for a registered tax, in the document language."""
    names = _names(country, tax_code)
    lang = (locale or "en").replace("_", "-").split("-")[0].lower()
    return names.get(lang) or names.get("en") or fallback


def names_of(label: str) -> set[str]:
    """``label`` and the names the same registered tax has in the other document languages."""
    own = (label or "").strip()
    if not own:
        return set()
    out = {own}
    for codes in _labels().values():
        for entry in codes.values():
            names = {n for n in (entry.get("labels") or {}).values() if n}
            if own.casefold() in {n.casefold() for n in names}:
                out |= names
    return out


def relabel(components: Iterable[Mapping[str, Any]], country: str, locale: str | None) -> list[dict[str, str]]:
    """Registered taxes renamed for another document language. A name somebody typed is kept."""
    out = normalise(components)
    known = _labels().get((country or "").upper(), {})
    for c in out:
        codes = [c["code"]] if c["code"] else list(known)
        code = next((k for k in codes if c["label"] in _names(country, k).values()), None)
        if code:
            c["label"] = label_for(country, code, locale, c["label"])
    return out
