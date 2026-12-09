# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Every number an agent reads or writes must trace to a source.

Two directions, one rule:

* **Answers** (:func:`untraced_numbers`): a tool's one-line summary may state only numbers
  that exist in the structured data returned with it (compared as normalised decimals, so
  ``100`` equals ``100.0000``, and a rounded figure matches the value it rounds). A tool
  that states a number its data does not hold is a server bug and is refused at dispatch.
* **Claims** (:func:`ground_claims`): a quantity or rate an agent proposes must equal a number
  from a source that verified in the project (a measurement, a bill position, a cost item, a
  quote found in the sheet text, or the sum of such sources), or a value the server itself
  computed. A claim with no source is refused; one that rests only on a quote the sheet text
  does not contain is accepted and flagged, so the reviewer looks at it first.

Unit tokens (``m3``), ids, dates, ordinals (``2.3.1``) and quoted names are not numbers here.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from app.modules.mcp.provenance import EvidenceCheck

# Set False to flag instead of refuse (a tool author debugging a summary); tests pin the default.
STRICT = True
# Relative slack when a claimed figure is compared with a source figure (rounding on a drawing note).
CLAIM_TOLERANCE = Decimal("0.005")

_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?\b")
_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"|`[^`]*`")
_ORDINAL = re.compile(r"\b\d+(?:\.\d+){2,}\b")
_NUMBER = re.compile(r"(?<![\w.,])-?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?)(?![\w])")


def _to_decimal(raw: str) -> Decimal | None:
    text = raw.strip()
    if re.fullmatch(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?", text):
        text = text.replace(",", "")
    else:
        text = text.replace(",", ".")
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def extract_numbers(text: str) -> list[Decimal]:
    """The figures a sentence states, without ids, dates, ordinals, quoted names or number-in-a-word tokens."""
    cleaned = _QUOTED.sub(" ", text)
    for pattern in (_UUID, _DATE, _ORDINAL):
        cleaned = pattern.sub(" ", cleaned)
    out: list[Decimal] = []
    for match in _NUMBER.finditer(cleaned):
        value = _to_decimal(match.group(0))
        if value is not None:
            out.append(value)
    return out


def numeric_pool(data: Any) -> set[Decimal]:
    """Every number a payload holds: numeric values, numeric strings, and how many items each list or dict has."""
    pool: set[Decimal] = set()

    def walk(node: Any) -> None:
        if isinstance(node, bool) or node is None:
            return
        if isinstance(node, int | float | Decimal):
            try:
                pool.add(Decimal(str(node)))
            except InvalidOperation:
                return
        elif isinstance(node, str):
            if len(node) <= 40:
                value = _to_decimal(node)
                if value is not None:
                    pool.add(value)
            pool.update(extract_numbers(node)) if len(node) <= 400 else None
        elif isinstance(node, dict):
            pool.add(Decimal(len(node)))
            for item in node.values():
                walk(item)
        elif isinstance(node, list | tuple | set):
            pool.add(Decimal(len(node)))
            for item in node:
                walk(item)

    walk(data)
    return pool


def _matches(value: Decimal, pool: Iterable[Decimal]) -> bool:
    exponent = value.normalize().as_tuple().exponent
    places = -int(exponent) if isinstance(exponent, int) and exponent < 0 else 0
    step = Decimal(1).scaleb(-places)
    for candidate in pool:
        if candidate == value:
            return True
        try:
            if candidate.quantize(step) == value.quantize(step):
                return True
        except InvalidOperation:
            continue
    return False


def untraced_numbers(text: str, data: Any, extra: Iterable[Any] = ()) -> list[str]:
    """Figures in ``text`` that neither ``data`` nor ``extra`` contains."""
    pool = numeric_pool(data)
    for item in extra:
        pool |= numeric_pool(item)
    missing: list[str] = []
    for value in extract_numbers(text):
        if not _matches(value, pool):
            shown = format(value.normalize(), "f")
            if shown not in missing:
                missing.append(shown)
    return missing


@dataclass
class Claim:
    """One number an agent asserts and what, if anything, supports it."""

    field: str
    value: Decimal
    status: str = "ungrounded"  # verified | flagged | ungrounded
    source: str | None = None

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {"field": self.field, "value": format(self.value.normalize(), "f"), "status": self.status}
        if self.source:
            out["source"] = self.source
        return out


@dataclass
class GroundingReport:
    """Result of checking a proposal's numbers."""

    claims: list[Claim] = field(default_factory=list)
    untraced_in_rationale: list[str] = field(default_factory=list)

    @property
    def ungrounded(self) -> list[Claim]:
        return [c for c in self.claims if c.status == "ungrounded"]

    @property
    def level(self) -> str:
        if any(c.status == "flagged" for c in self.claims) or self.untraced_in_rationale:
            return "flagged"
        return "verified"

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {"level": self.level, "claims": [c.public() for c in self.claims]}
        if self.untraced_in_rationale:
            out["untraced_in_rationale"] = list(self.untraced_in_rationale)
        return out


def _close(claim: Decimal, source: Decimal) -> bool:
    if claim == source:
        return True
    if source == 0:
        return False
    return abs(claim - source) / abs(source) <= CLAIM_TOLERANCE


def ground_claims(
    claims: dict[str, Decimal],
    checks: list[EvidenceCheck],
    *,
    computed: dict[str, Decimal] | None = None,
    rationale: str | None = None,
    payload: Any = None,
) -> GroundingReport:
    """Match every claimed number to a source.

    Args:
        claims: ``{field: number}`` the agent asserted (a quantity, a rate, a height).
        checks: Evidence references already resolved in the project.
        computed: Numbers the server derived itself (a measurement computed from geometry), by field.
        rationale: The agent's sentence; figures in it must also trace.
        payload: The validated proposal payload, whose numbers a rationale may quote.
    """
    report = GroundingReport()
    computed = computed or {}
    solid = [c for c in checks if c.status == "verified" and c.number is not None]
    quoted = [c for c in checks if c.status == "unverified" and c.number is not None]
    measurement_sum = sum((c.number for c in solid if c.ref.kind == "measurement" and c.number is not None), Decimal(0))
    for name, value in claims.items():
        claim = Claim(field=name, value=value)
        if name in computed and _close(value, computed[name]):
            claim.status, claim.source = "verified", "computed by the server from the geometry"
        else:
            hit = next((c for c in solid if c.number is not None and _close(value, c.number)), None)
            if hit is not None:
                claim.status, claim.source = "verified", f"{hit.ref.kind}:{hit.ref.id}"
            elif measurement_sum and _close(value, measurement_sum):
                claim.status, claim.source = "verified", "sum of the cited measurements"
            else:
                soft = next((c for c in quoted if c.number is not None and _close(value, c.number)), None)
                if soft is not None:
                    claim.status, claim.source = (
                        "flagged",
                        f"{soft.ref.kind}:{soft.ref.id} (quote not found in the sheet text)",
                    )
        report.claims.append(claim)
    if rationale:
        known: list[Any] = [payload, computed, {c.ref.id: c.number for c in checks}, [c.ref.value for c in checks]]
        known.append([str(v) for v in claims.values()])
        report.untraced_in_rationale = untraced_numbers(rationale, {}, known)
    return report
