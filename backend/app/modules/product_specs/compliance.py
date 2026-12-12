# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pure product-spec logic: parameter compliance, approval rules, cost exposure.

Nothing here touches the database, so every rule is unit-tested directly.

Compliance is three-valued on purpose. A catalogue item that does not state a
parameter is ``unknown``, not ``fail``: the supplier may simply not have filled
the field, and a reviewer must look rather than have the item silently dropped.
The operators follow ``bim_requirements`` (``eq``/``in``/``between``/``exists``)
but compare numbers as :class:`~decimal.Decimal`, never float.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

CONSTRAINTS: tuple[str, ...] = ("min", "max", "equals", "in", "between", "exists")
PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"
UNCONFIRMED_STATUSES: frozenset[str] = frozenset({"placeholder", "candidates"})
CONFIRMED_STATUSES: frozenset[str] = frozenset({"approved", "procured"})
DERIVED_BASES: tuple[str, ...] = ("per_unit", "per_m2", "per_m", "per_piece", "per_perimeter")
# Spec types the client signs off on approval: a named product with no "or equal".
CLIENT_SIGNOFF_TYPES: frozenset[str] = frozenset({"proprietary"})


class ApprovalError(ValueError):
    """An approval request that the rules refuse; ``code`` is a stable key."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def to_decimal(value: Any) -> Decimal | None:
    """Coerce a number-like value to a finite Decimal, else ``None``."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    try:
        number = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _lookup(specifications: Mapping[str, Any], name: str) -> Any:
    """Find ``name`` in the item's specifications, case-insensitively."""
    if name in specifications:
        return specifications[name]
    lowered = name.strip().lower()
    for key, value in specifications.items():
        if str(key).strip().lower() == lowered:
            return value
    return None


def _equal(actual: Any, expected: Any) -> bool:
    a, b = to_decimal(actual), to_decimal(expected)
    if a is not None and b is not None:
        return a == b
    return str(actual).strip().lower() == str(expected).strip().lower()


def check_param(param: Mapping[str, Any], specifications: Mapping[str, Any] | None) -> dict[str, Any]:
    """Check one required parameter against a catalogue item's specifications.

    The item may state a value plainly (``{"fire_rating": "EI60"}``) or with a
    unit (``{"thickness": {"value": 12.5, "unit": "mm"}}``). A unit that differs
    from the required unit is ``unknown``: no conversion is guessed.

    Returns:
        ``{"name", "constraint", "value", "unit", "actual", "result", "reason"}``.
    """
    name = str(param.get("name") or "").strip()
    constraint = str(param.get("constraint") or "equals").strip().lower()
    expected = param.get("value")
    unit = (param.get("unit") or "").strip()
    row: dict[str, Any] = {
        "name": name,
        "constraint": constraint,
        "value": expected,
        "unit": unit,
        "actual": None,
        "result": UNKNOWN,
        "reason": "",
    }
    raw = _lookup(specifications or {}, name) if name else None
    actual = raw
    if isinstance(raw, Mapping):
        actual = raw.get("value")
        actual_unit = str(raw.get("unit") or "").strip()
        if unit and actual_unit and actual_unit.lower() != unit.lower():
            row.update(actual=actual, reason="unit_mismatch")
            return row
    row["actual"] = actual
    if actual is None or (isinstance(actual, str) and not actual.strip()):
        row["reason"] = "not_stated"
        return row
    if constraint not in CONSTRAINTS:
        row["reason"] = "unknown_constraint"
        return row

    ok: bool | None
    if constraint == "exists":
        ok = True
    elif constraint == "equals":
        ok = _equal(actual, expected)
    elif constraint == "in":
        options = expected if isinstance(expected, list | tuple) else [expected]
        ok = any(_equal(actual, option) for option in options)
    else:
        number = to_decimal(actual)
        if constraint == "between":
            bounds = expected if isinstance(expected, list | tuple) and len(expected) == 2 else (None, None)
            low, high = to_decimal(bounds[0]), to_decimal(bounds[1])
            limits_ok = low is not None and high is not None
        else:
            low = high = to_decimal(expected)
            limits_ok = low is not None
        if number is None or not limits_ok:
            row["reason"] = "not_numeric"
            return row
        if constraint == "min":
            ok = number >= low  # type: ignore[operator]
        elif constraint == "max":
            ok = number <= high  # type: ignore[operator]
        else:
            ok = low <= number <= high  # type: ignore[operator]
    row["result"] = PASS if ok else FAIL
    return row


def overall_result(results: Iterable[str]) -> str:
    """Any fail fails; otherwise any unknown is unknown; otherwise pass."""
    values = list(results)
    if FAIL in values:
        return FAIL
    if UNKNOWN in values:
        return UNKNOWN
    return PASS


def evaluate_compliance(
    required_params: Iterable[Mapping[str, Any]] | None, specifications: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Per-parameter and overall compliance of one item against a spec."""
    params = []
    for p in required_params or []:
        if isinstance(p, Mapping):
            row = check_param(p, specifications)
            row["mandatory"] = bool(p.get("mandatory", True))
            params.append(row)
    # Optional parameters are reported but never decide equivalence.
    return {"overall": overall_result(p["result"] for p in params if p["mandatory"]), "params": params}


def check_approval(
    *,
    spec_status: str,
    compliance_overall: str,
    candidate_decision: str,
    override_reason: str | None,
    change_reason: str | None,
    is_supplier_change: bool,
    proposer_id: str | None = None,
    approver_id: str | None = None,
    spec_type: str = "",
    mandatory_param_count: int = 1,
    missing_evidence: list[str] | None = None,
) -> None:
    """Refuse an approval the rules do not allow.

    * the user who proposed a candidate never approves it;
    * a rejected candidate cannot be approved without being re-proposed;
    * a non-compliant or unverified candidate needs a written override reason;
    * replacing an approved or ordered supplier (a substitution) needs a written change reason;
    * a performance spec with no mandatory parameter cannot be approved at all;
    * missing or expired mandatory evidence needs a written override reason.

    Raises:
        ApprovalError: With a stable ``code`` the API and UI map to a message.
    """
    if proposer_id and approver_id and str(proposer_id) == str(approver_id):
        raise ApprovalError("self_approval", "The user who proposed this candidate cannot approve it.")
    if candidate_decision == "rejected":
        raise ApprovalError("candidate_rejected", "A rejected candidate cannot be approved.")
    if compliance_overall != PASS and not (override_reason or "").strip():
        raise ApprovalError(
            "override_required",
            f"The candidate's compliance is '{compliance_overall}'; approving it needs an override reason.",
        )
    if is_supplier_change and not (change_reason or "").strip():
        raise ApprovalError(
            "change_reason_required", "Replacing the approved supplier or its rate needs a change reason."
        )
    if spec_type == "performance" and mandatory_param_count == 0:
        raise ApprovalError(
            "performance_without_params", "A performance spec needs at least one mandatory parameter before approval."
        )
    if missing_evidence and not (override_reason or "").strip():
        raise ApprovalError(
            "evidence_missing",
            "Mandatory evidence is missing or expired (" + ", ".join(missing_evidence) + "); "
            "approving needs an override reason.",
        )


def missing_evidence(
    required_params: Iterable[Mapping[str, Any]] | None,
    evidence: Iterable[Mapping[str, Any]] | None,
    today: date,
) -> list[str]:
    """Evidence types a mandatory parameter asks for that the candidate lacks or holds expired.

    An evidence row counts while ``valid_until`` is empty or not before ``today``.
    """
    valid: set[str] = set()
    for ev in evidence or []:
        kind = str(ev.get("evidence_type") or "").strip().lower()
        until = ev.get("valid_until")
        if isinstance(until, str) and until:
            try:
                until = date.fromisoformat(until[:10])
            except ValueError:
                until = None
        if kind and (until is None or until >= today):
            valid.add(kind)
    wanted: list[str] = []
    for p in required_params or []:
        kind = str(p.get("evidence_type") or "").strip().lower() if isinstance(p, Mapping) else ""
        if kind and p.get("mandatory", True) and kind not in valid and kind not in wanted:
            wanted.append(kind)
    return wanted


def convert_rate(unit_rate: Decimal | None, fx_rate: Decimal | None) -> Decimal | None:
    """Candidate rate in the spec currency: ``unit_rate x fx_rate``, kept to 4 places."""
    if unit_rate is None or fx_rate is None:
        return None
    return (unit_rate * fx_rate).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def allowance_entries(old_commitment: Decimal | None, new_commitment: Decimal | None) -> list[tuple[str, Decimal]]:
    """Ledger rows that move an allowance from one committed cost to the next.

    The allowance holds the benchmark; what is drawn always nets to the approved
    commitment. A dearer commitment draws the difference, a cheaper one releases
    it back as a positive ``release`` row, never as a negative drawdown.
    """
    if new_commitment is None:
        return []
    delta = new_commitment - (old_commitment or Decimal("0"))
    if delta > 0:
        return [("drawdown", delta)]
    if delta < 0:
        return [("release", -delta)]
    return []


def needs_client_approval(spec_type: str, variance_pct: Decimal | None, threshold_pct: Decimal) -> bool:
    """A named product without "or equal", or a swap moving the rate past the threshold."""
    if spec_type in CLIENT_SIGNOFF_TYPES:
        return True
    return variance_pct is not None and abs(variance_pct) > threshold_pct


def derived_lines(rules: Iterable[Mapping[str, Any]] | None, parent_qty: Decimal) -> list[dict[str, Any]]:
    """Quantities derived from the parent quantity: ``qty x factor x (1 + waste %)``.

    A rule without a ``source`` is reported with ``applied=False`` and no quantity:
    an unsourced factor is shown, never priced.
    """
    out: list[dict[str, Any]] = []
    for rule in rules or []:
        if not isinstance(rule, Mapping):
            continue
        factor = to_decimal(rule.get("factor"))
        waste = to_decimal(rule.get("waste_pct")) or Decimal("0")
        sourced = bool(str(rule.get("source") or "").strip())
        qty = None
        if sourced and factor is not None:
            qty = parent_qty * factor * (Decimal("1") + waste / Decimal("100"))
            qty = qty.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        out.append({**dict(rule), "quantity": str(qty) if qty is not None else None, "applied": qty is not None})
    return out


@dataclass(frozen=True)
class SpecFigures:
    """The numbers one spec contributes to the exposure summary."""

    status: str
    currency: str
    quantity: Decimal
    benchmark_unit_rate: Decimal | None
    approved_unit_rate: Decimal | None


def empty_bucket() -> dict[str, Any]:
    zero = Decimal("0")
    return {
        "unconfirmed_count": 0,
        "unconfirmed_at_benchmark": zero,
        "unpriced_count": 0,
        "approved_count": 0,
        "approved_cost": zero,
        "approved_at_benchmark": zero,
        "variance": zero,
    }


def compute_exposure(specs: Iterable[SpecFigures]) -> dict[str, dict[str, Any]]:
    """Cost exposure per currency.

    * ``unconfirmed_at_benchmark``: quantity x benchmark over placeholder and
      candidate specs; ``unpriced_count`` counts those with no benchmark at all.
    * ``approved_cost``: quantity x approved rate over approved and procured specs.
    * ``variance``: approved cost minus the benchmark it replaced, over approved
      specs that carry both rates (so a missing benchmark never reads as savings).
    """
    out: dict[str, dict[str, Any]] = {}
    for spec in specs:
        bucket = out.setdefault((spec.currency or "").upper(), empty_bucket())
        qty = spec.quantity or Decimal("0")
        if spec.status in UNCONFIRMED_STATUSES:
            bucket["unconfirmed_count"] += 1
            if spec.benchmark_unit_rate is None:
                bucket["unpriced_count"] += 1
            else:
                bucket["unconfirmed_at_benchmark"] += qty * spec.benchmark_unit_rate
        elif spec.status in CONFIRMED_STATUSES:
            bucket["approved_count"] += 1
            if spec.approved_unit_rate is not None:
                cost = qty * spec.approved_unit_rate
                bucket["approved_cost"] += cost
                if spec.benchmark_unit_rate is not None:
                    bench = qty * spec.benchmark_unit_rate
                    bucket["approved_at_benchmark"] += bench
                    bucket["variance"] += cost - bench
    return out
