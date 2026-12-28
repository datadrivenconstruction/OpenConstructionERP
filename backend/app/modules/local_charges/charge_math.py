# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Local-charge calculation: which rule applies on a day, and what it comes to.

Pure functions on :class:`ChargeRule`, no database. Two principles hold everywhere:

* nothing is guessed. No rule, two rules, an incomplete rule, an unknown base or another
  currency all give a status and no amount;
* only a reviewed rule reaches the total. An unreviewed one gives a provisional amount.

Versions: rules of one ``chain_id`` replace each other. From the first day of a newer reviewed
version the older ones no longer apply, also after the newer one has ended, so a repealed charge
does not fall back to its former rate. An unreviewed newer version waits beside the reviewed one,
and so does an unreviewed rule entered a second time for the same charge.

Not modelled: a condition that chooses between rates of one charge, such as the kind of work.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from itertools import combinations
from typing import Any

from app.core.currency_registry import minor_units

METHODS: tuple[str, ...] = ("flat", "whole_base", "marginal", "fixed")
BASES: tuple[str, ...] = ("construction_cost", "contract_value", "gross_receipts", "taxable_sales")
_BRACKET_METHODS = frozenset({"whole_base", "marginal"})
_ZERO = Decimal(0)
_HUNDRED = Decimal(100)
#: Statuses whose amount counts in the total, i.e. the charge is settled.
SETTLED: frozenset[str] = frozenset({"reviewed", "exempt"})


def normalise(text: str | None, separator: str = "-") -> str:
    """A comparison key: no case, no Latin accents, one separator between words."""
    out: list[str] = []
    for char in unicodedata.normalize("NFKD", (text or "").casefold()):
        if "\u0300" <= char <= "\u036f":
            continue
        # Letters, digits and the marks of non-Latin scripts stay; the rest separates words.
        out.append(char if unicodedata.category(char)[0] in "LNM" else " ")
    return unicodedata.normalize("NFC", separator.join("".join(out).split()))


@dataclass(frozen=True)
class Place:
    """Country, region and municipality; a blank part means the whole wider area."""

    country: str
    region: str = ""
    municipality: str = ""

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.country.strip().upper(), normalise(self.region), normalise(self.municipality))

    def covers(self, other: Place) -> bool:
        """Whether a rule for this place applies to a site in ``other``."""
        mine, theirs = self.key, other.key
        return mine[0] == theirs[0] and all(a in ("", b) for a, b in zip(mine[1:], theirs[1:], strict=True))

    def meets(self, other: Place) -> bool:
        """Whether some site can lie in both places."""
        mine, theirs = self.key, other.key
        return mine[0] == theirs[0] and all(not a or not b or a == b for a, b in zip(mine[1:], theirs[1:], strict=True))

    @property
    def label(self) -> str:
        return ", ".join(part for part in (self.municipality, self.region, self.country) if part)


@dataclass(frozen=True)
class Bracket:
    """A rate up to and including ``up_to``; ``None`` is the open top bracket."""

    up_to: Decimal | None
    rate_pct: Decimal | None


@dataclass(frozen=True)
class ChargeRule:
    """One version of one charge in one place."""

    id: str
    chain_id: str
    version: int
    place: Place
    charge_code: str
    charge_name: str
    base: str
    currency: str
    method: str | None
    valid_from: date
    valid_until: date | None = None
    rate_pct: Decimal | None = None
    fixed_amount: Decimal | None = None
    brackets: tuple[Bracket, ...] = ()
    exempt_amount: Decimal | None = None
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    exemptions: tuple[str, ...] = ()
    source_title: str = ""
    source_article: str = ""
    source_url: str = ""
    notes: str = ""
    reviewed: bool = False
    withdrawn: bool = False
    entered_by: str | None = None
    reviewed_by: str | None = None


@dataclass(frozen=True)
class Computed:
    """The amount of one rule and how it was reached."""

    amount: Decimal
    chargeable: Decimal
    steps: tuple[dict[str, str], ...]
    limited_by: str | None = None


def plain(value: Decimal) -> str:
    """An exact decimal without exponent or trailing zeros."""
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def round_money(value: Decimal, currency: str) -> Decimal:
    """Round half up to the smallest unit the currency has."""
    return value.quantize(Decimal(1).scaleb(-minor_units(currency)), rounding=ROUND_HALF_UP)


def bracket_problems(brackets: Sequence[Bracket]) -> list[str]:
    """What keeps a ladder from covering every base exactly once.

    ``empty``: no bracket. ``rate``: a bracket without a rate. ``order``: limits that do not
    rise, or an open bracket below another. ``open_top``: nothing above the last limit.
    """
    if not brackets:
        return ["empty"]
    problems: list[str] = []
    if any(b.rate_pct is None for b in brackets):
        problems.append("rate")
    limits = [b.up_to for b in brackets]
    if limits[-1] is not None:
        problems.append("open_top")
    reached = _ZERO
    for limit in limits if limits[-1] is not None else limits[:-1]:
        if limit is None or limit <= reached:
            problems.append("order")
            break
        reached = limit
    return problems


def is_computable(rule: ChargeRule) -> bool:
    """Whether the rule says enough to calculate an amount."""
    if rule.method == "flat":
        return rule.rate_pct is not None
    if rule.method == "fixed":
        return rule.fixed_amount is not None
    return rule.method in _BRACKET_METHODS and not bracket_problems(rule.brackets)


def compute_amount(rule: ChargeRule, base_amount: Decimal) -> Computed | None:
    """The charge on ``base_amount``, or ``None`` when the rule is incomplete.

    The exempt amount comes off first and the brackets are read on what is left. The minimum
    and maximum apply last, and only when something is chargeable.
    """
    if not is_computable(rule):
        return None
    if rule.method == "fixed":
        amount = round_money(rule.fixed_amount or _ZERO, rule.currency)
        return Computed(amount, base_amount, ())
    chargeable = max(_ZERO, base_amount - (rule.exempt_amount or _ZERO))
    parts: list[tuple[Decimal, Decimal]] = []
    if rule.method == "flat":
        parts.append((chargeable, rule.rate_pct or _ZERO))
    elif rule.method == "whole_base":
        reached = next(b for b in rule.brackets if b.up_to is None or chargeable <= b.up_to)
        parts.append((chargeable, reached.rate_pct or _ZERO))
    else:
        below = _ZERO
        for bracket in rule.brackets:
            top = chargeable if bracket.up_to is None else min(chargeable, bracket.up_to)
            if top <= below:
                break
            parts.append((top - below, bracket.rate_pct or _ZERO))
            below = top
    steps = tuple(
        {"on": plain(on), "rate_pct": plain(rate), "amount": plain(on * rate / _HUNDRED)} for on, rate in parts
    )
    raw = sum((on * rate / _HUNDRED for on, rate in parts), _ZERO)
    limited_by = None
    if chargeable > _ZERO:
        if rule.minimum is not None and raw < rule.minimum:
            raw, limited_by = rule.minimum, "minimum"
        if rule.maximum is not None and raw > rule.maximum:
            raw, limited_by = rule.maximum, "maximum"
    return Computed(round_money(raw, rule.currency), chargeable, steps, limited_by)


def in_force(chain: Iterable[ChargeRule], on: date) -> tuple[ChargeRule | None, ChargeRule | None]:
    """The version of one chain that applies on a day, and an unreviewed newer one waiting beside it.

    Without a reviewed version in force the unreviewed one is returned as the applying rule; its
    ``reviewed`` flag tells the two cases apart.
    """
    started = [r for r in chain if not r.withdrawn and r.valid_from <= on]
    reviewed = max((r for r in started if r.reviewed), key=lambda r: r.version, default=None)
    floor = reviewed.version if reviewed else 0
    draft = max((r for r in started if not r.reviewed and r.version > floor), key=lambda r: r.version, default=None)
    reviewed, draft = (
        r if r is not None and (r.valid_until is None or on <= r.valid_until) else None for r in (reviewed, draft)
    )
    return (reviewed, draft) if reviewed else (draft, None)


def last_started(chain: Iterable[ChargeRule], on: date) -> ChargeRule | None:
    """The version that spoke last by ``on``, reviewed before unreviewed; ``None`` before the first day."""
    started = [r for r in chain if not r.withdrawn and r.valid_from <= on]
    return max(started, key=lambda r: (r.reviewed, r.version), default=None)


def group_chains(rules: Iterable[ChargeRule]) -> dict[str, list[ChargeRule]]:
    """Rules by chain, in the order given."""
    chains: dict[str, list[ChargeRule]] = {}
    for rule in rules:
        chains.setdefault(rule.chain_id, []).append(rule)
    return chains


def open_versions(chain: Iterable[ChargeRule]) -> list[ChargeRule]:
    """Versions of one chain that still say something: not withdrawn, not replaced from their first day."""
    live = [r for r in chain if not r.withdrawn]
    return [
        r
        for r in live
        if not any(
            n.version > r.version and n.valid_from <= r.valid_from and (n.reviewed or not r.reviewed) for n in live
        )
    ]


def overlaps(rules: Iterable[ChargeRule]) -> list[tuple[ChargeRule, ChargeRule]]:
    """Pairs of rules for the same charge that would both apply to one site on one day."""
    # Place and charge are the same in every version of a chain, so the first one speaks for it.
    by_charge: dict[tuple[str, str], list[list[ChargeRule]]] = {}
    for chain in group_chains(r for r in rules if not r.withdrawn).values():
        by_charge.setdefault((chain[0].place.key[0], chain[0].charge_code), []).append(chain)
    pairs = (pair for chains in by_charge.values() for pair in combinations(chains, 2))
    found: list[tuple[ChargeRule, ChargeRule]] = []
    for left, right in pairs:
        if not left[0].place.meets(right[0].place):
            continue
        # What applies only ever changes on one of these days, so they are the only ones to test.
        days = {r.valid_from for r in (*left, *right)}
        days |= {
            r.valid_until + timedelta(days=1) for r in (*left, *right) if r.valid_until and r.valid_until < date.max
        }
        for day in sorted(days):
            a, b = in_force(left, day)[0], in_force(right, day)[0]
            if a and b:
                found.append((a, b))
                break
    return found


def _source(rule: ChargeRule) -> dict[str, Any]:
    return {
        "rule_id": rule.id,
        "version": rule.version,
        "place": rule.place.label,
        "reviewed": rule.reviewed,
        "valid_from": rule.valid_from.isoformat(),
        "valid_until": rule.valid_until.isoformat() if rule.valid_until else None,
        "source_title": rule.source_title,
        "source_article": rule.source_article,
        "source_url": rule.source_url,
    }


def _line(code: str, name: str, status: str, **extra: Any) -> dict[str, Any]:
    line: dict[str, Any] = {
        "charge_code": code,
        "charge_name": name,
        "status": status,
        "amount": None,
        "rule_id": None,
        "version": None,
        "base": None,
        "base_amount": None,
        "chargeable": None,
        "method": None,
        "steps": [],
        "limited_by": None,
        "exemptions": [],
        "notes": "",
        "pending_rule_id": None,
        "duplicates": [],
        "rules": [],
    }
    return {**line, **extra}


def _rule_line(
    rule: ChargeRule,
    pending: ChargeRule | None,
    bases: Mapping[str, Decimal],
    currency: str,
    declared: frozenset[str],
    duplicates: Sequence[ChargeRule],
) -> dict[str, Any]:
    base_amount = bases.get(rule.base)
    common = {
        **_source(rule),
        "base": rule.base,
        "base_amount": None if base_amount is None else plain(base_amount),
        "method": rule.method,
        "exemptions": list(rule.exemptions),
        "notes": rule.notes,
        "pending_rule_id": pending.id if pending else None,
        "duplicates": [_source(r) for r in duplicates],
        "rules": [_source(rule)],
    }
    code, name = rule.charge_code, rule.charge_name
    if not is_computable(rule):
        return _line(code, name, "incomplete", **common)
    if rule.currency.upper() != currency.upper():
        return _line(code, name, "currency", **common)
    if rule.reviewed and declared & {normalise(e) for e in rule.exemptions}:
        return _line(code, name, "exempt", **common, amount=str(round_money(_ZERO, currency)))
    if base_amount is None and rule.method != "fixed":
        return _line(code, name, "base_missing", **common)
    computed = compute_amount(rule, base_amount if base_amount is not None else _ZERO)
    if computed is None:  # pragma: no cover - is_computable was asked above
        return _line(code, name, "incomplete", **common)
    return _line(
        code,
        name,
        "reviewed" if rule.reviewed else "provisional",
        **common,
        amount=str(computed.amount),
        chargeable=plain(computed.chargeable),
        steps=list(computed.steps),
        limited_by=computed.limited_by,
    )


def _charge_line(
    code: str,
    name: str | None,
    here: Sequence[tuple[ChargeRule, ChargeRule | None]],
    elsewhere: Sequence[ChargeRule],
    ended: Sequence[ChargeRule],
    bases: Mapping[str, Decimal],
    currency: str,
    declared: frozenset[str],
) -> dict[str, Any]:
    """One charge from the rules in force ``here``, those that may apply ``elsewhere`` and the ``ended`` ones."""
    applying = [pair for pair in here if pair[0].reviewed] or list(here)
    if len(applying) > 1:
        rules = [rule for rule, _ in applying]
        return _line(code, name or rules[0].charge_name, "conflict", rules=[_source(r) for r in rules])
    reviewed = bool(applying) and applying[0][0].reviewed
    # Only a reviewed rule can compete with a reviewed amount; an unreviewed one is reported beside it.
    unsure = [r for r in elsewhere if r.reviewed or not reviewed]
    if unsure:
        rules = [*(rule for rule, _ in applying), *unsure]
        return _line(code, name or rules[0].charge_name, "place_incomplete", rules=[_source(r) for r in rules])
    if applying:
        rule, pending = applying[0]
        duplicates = [*(r for r, _ in here if r is not rule), *elsewhere]
        return _rule_line(rule, pending, bases, currency, declared, duplicates)
    if ended:
        return _line(code, name or ended[0].charge_name, "expired", rules=[_source(r) for r in ended])
    return _line(code, name or code, "missing")


def calculate_place(
    rules: Iterable[ChargeRule],
    place: Place,
    on: date,
    bases: Mapping[str, Decimal],
    currency: str,
    *,
    exemptions: Iterable[str] = (),
    expected: Iterable[tuple[str, str]] = (),
) -> dict[str, Any]:
    """Every local charge for a site on a day.

    Args:
        rules: Rules of any place. One for a narrower place than ``place`` names is reported as
            ``place_incomplete``, because the site may lie in it.
        place: Where the site is.
        on: The day the charge is due, which selects the version.
        bases: Known base amounts by base code. A base left out is unknown, not zero.
        currency: Currency of the base amounts.
        exemptions: Exemptions the user claims; they count only where a reviewed rule lists them.
        expected: ``(code, name)`` of charges to report as missing when no rule applies.

    Returns:
        ``charges`` in code order, ``total`` over settled charges only, ``provisional_total``
        beside it, and ``complete``, which is true only when every charge is settled.
    """
    here: dict[str, list[tuple[ChargeRule, ChargeRule | None]]] = {}
    elsewhere: dict[str, list[ChargeRule]] = {}
    ended: dict[str, list[ChargeRule]] = {}
    for chain in group_chains(r for r in rules if r.place.meets(place)).values():
        current, pending = in_force(chain, on)
        if current is None:
            last = last_started(chain, on)
            if last is not None:
                ended.setdefault(last.charge_code, []).append(last)
        elif current.place.covers(place):
            here.setdefault(current.charge_code, []).append((current, pending))
        else:
            elsewhere.setdefault(current.charge_code, []).append(current)
    declared = frozenset(normalise(e) for e in exemptions if normalise(e))
    names = dict(expected)
    found = here.keys() | elsewhere.keys() | ended.keys()
    charges = [
        _charge_line(
            code,
            names.get(code),
            here.get(code, []),
            elsewhere.get(code, []),
            ended.get(code, []),
            bases,
            currency,
            declared,
        )
        for code in [*names, *sorted(found - names.keys())]
    ]

    def _sum(statuses: Iterable[str]) -> str:
        amounts = (Decimal(c["amount"]) for c in charges if c["status"] in statuses)
        return str(round_money(sum(amounts, _ZERO), currency))

    return {
        "place": {"country": place.key[0], "region": place.region, "municipality": place.municipality},
        "date": on.isoformat(),
        "currency": currency.upper(),
        "charges": charges,
        "total": _sum(SETTLED),
        "provisional_total": _sum({"provisional"}),
        "complete": bool(charges) and all(c["status"] in SETTLED for c in charges),
    }
