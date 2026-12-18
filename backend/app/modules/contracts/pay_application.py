# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Schedule-of-values payment-application math, the same in every market.

A progress claim read against the contract's schedule of values gives a
summary (contract sum to date, work completed, retention, previous
certificates, amount due) and a continuation sheet (one row per schedule
line with previous / this period / stored / total / balance / retention).
Which printed form carries those figures is a market's business: forms
register through :mod:`app.modules.contracts.pay_application_forms` from the
regional pack that owns them. The builder names keep the column letters
(``g702`` summary, ``g703`` continuation) the regional forms print.

This module is deliberately additive on top of the existing progress-claim
engine (``ContractsService``/``ProgressClaim``/``ProgressClaimLine``). It does
NOT duplicate the claim FSM, the retention math or the finance invoice bridge.
What it adds is:

* the G703 continuation-line math (:func:`build_g703_line`),
* the single-row sheet for a contract billed without a schedule of values
  (:func:`build_cost_of_work_row`),
* column I from the retention engine's snapshot
  (:func:`apply_retention_snapshot`), and
* the G702 summary roll-up (:func:`build_g702_summary`).

All money is ``Decimal``; no float ever touches a currency value. The builders
are pure functions with hand-verifiable arithmetic so they can be unit-tested
against fixtures without a database. Monetary rounding uses the supplied currency's
minor unit (two decimals when unspecified); percentages retain two decimals.
This presentation layer does not recompute stored retention or recover precision
already rounded by an upstream accrual or certification calculation.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Any

from app.core.currency_registry import money_quantum

DEC_ZERO = Decimal("0")
DEC_HUNDRED = Decimal("100")

#: Rows of the change summary, in the order the document prints them.
_CHANGE_BUCKETS = ("previous", "this_period", "later", "undated")


def _dec(value: Any) -> Decimal:
    """Coerce any stored money/number to Decimal, treating None/blank as 0."""
    if value in (None, ""):
        return DEC_ZERO
    return Decimal(str(value))


def _q(value: Decimal, currency: str = "") -> Decimal:
    """Round money to the currency unit; unspecified currencies retain 2 dp."""
    return value.quantize(money_quantum(currency), rounding=ROUND_HALF_UP)


def _allocate_to_cents(exact: list[Decimal], currency: str = "") -> list[Decimal]:
    """Round a column to currency units so its rows add up to its rounded total.

    The historical helper name refers to the default two-decimal currency.

    Each row goes down to the cent below it (towards minus infinity, so a
    credit row behaves like any other), and the cents the column is then short
    of ``_q(sum(exact))`` go one each to the rows that lost the most in
    rounding, ties in row order. The printed column therefore adds up to the
    rounded total of the exact figures instead of drifting from it: a hundred
    rows of 1000.05 print a 10% retainage of 10,000.50, where rounding each
    row on its own and adding the results gives 10,001.00.

    Deliberately not :func:`app.modules.contracts.retention.allocate_cents`,
    which is right for its own job and wrong for this one: it gives no share to
    a weight that is not positive, because a credit line holds no retention of
    its own. A credit line still has a scheduled value and a total to date, so
    here it takes its cent like any other row.
    """
    if not exact:
        return []
    quantum = money_quantum(currency)
    floors = [value.quantize(quantum, rounding=ROUND_FLOOR) for value in exact]
    short = int((_q(sum(exact, DEC_ZERO), currency) - sum(floors, DEC_ZERO)) / quantum)
    allocated = list(floors)
    # Largest rounding loss first, then row order, so the result is stable.
    for index in sorted(range(len(exact)), key=lambda i: (-(exact[i] - floors[i]), i))[:short]:
        allocated[index] += quantum
    return allocated


def build_g703_line(
    contract_line: Any,
    claim_line: Any | None,
    *,
    line_number: int,
    retainage_percent: Decimal,
    previous_when_unbilled: Decimal = DEC_ZERO,
    currency: str = "",
) -> dict[str, Any]:
    """Build one G703 continuation row from a SoV line + its claim line.

    Maps onto the standard AIA G703 columns:

    * A  item number
    * B  description of work
    * C  scheduled value (the contract/SoV line total)
    * D  work completed from previous applications
    * E  work completed this period
    * F  materials presently stored (not in D or E)
    * G  total completed and stored to date (= D + E + F)
    * G% percent G / C
    * H  balance to finish (= C - G)
    * I  retainage (= retainage_percent x G)

    ``claim_line`` may be ``None`` for an SoV line not billed in this period;
    its E and F columns are then zero and column D is
    ``previous_when_unbilled``, what the earlier claims billed on the line,
    so the line still counts in line 4. Previous-period value (column D) is read
    from the claim line's ``prior_completed_value`` when present, else derived
    from ``cumulative_completed_value - period_completed_value``. Stored
    materials (column F) come from ``materials_stored_value`` if present, else
    from the claim-line metadata key ``materials_stored_value`` (no DDL needed).

    All amounts are ``Decimal`` rounded to the currency's minor unit.
    """
    exact = _exact_columns(
        contract_line,
        claim_line,
        retainage_percent=retainage_percent,
        previous_when_unbilled=previous_when_unbilled,
    )
    return _fill_row(
        line_number=line_number,
        item_number=_item_number(contract_line, line_number),
        description=getattr(contract_line, "description", "") or "",
        scheduled=exact["scheduled"],
        previous=_q(exact["previous"], currency),
        stored=_q(exact["stored"], currency),
        total=_q(exact["total"], currency),
        retainage=_q(exact["retainage"], currency),
        retainage_stored=_q(exact["retainage_stored"], currency),
        currency=currency,
    )


def _item_number(contract_line: Any, line_number: int) -> str:
    """Column A: the SoV line's own code, or its position on the sheet."""
    return getattr(contract_line, "code", "") or str(line_number)


def _exact_columns(
    contract_line: Any,
    claim_line: Any | None,
    *,
    retainage_percent: Decimal,
    previous_when_unbilled: Decimal = DEC_ZERO,
) -> dict[str, Decimal]:
    """The G703 columns for one row, unrounded.

    Everything the sheet prints is worked out here at full precision; rounding
    to cents happens once, over the whole column, in :func:`build_g703`. A
    percentage of an odd-cent scheduled value is rarely a whole cent, so
    rounding each row before adding them up is what made the totals drift.
    """
    scheduled = _dec(getattr(contract_line, "total_value", 0))

    if claim_line is None:
        previous = _dec(previous_when_unbilled)
        this_period = DEC_ZERO
        stored = DEC_ZERO
    else:
        this_period = _dec(getattr(claim_line, "period_completed_value", 0))
        # Column D: prefer an explicit prior-value column when the schema has
        # it; otherwise derive from the running cumulative minus this period.
        prior_attr = getattr(claim_line, "prior_completed_value", None)
        if prior_attr not in (None, ""):
            previous = _dec(prior_attr)
        else:
            cumulative = _dec(getattr(claim_line, "cumulative_completed_value", 0))
            previous = cumulative - this_period
            if previous < DEC_ZERO:
                previous = DEC_ZERO
        # Column F: stored materials, from a dedicated column or metadata.
        stored_attr = getattr(claim_line, "materials_stored_value", None)
        if stored_attr not in (None, ""):
            stored = _dec(stored_attr)
        else:
            meta = getattr(claim_line, "metadata_", None) or {}
            stored = _dec(meta.get("materials_stored_value")) if isinstance(meta, dict) else DEC_ZERO

    total_to_date = previous + this_period + stored
    return {
        "scheduled": scheduled,
        "previous": previous,
        "this_period": this_period,
        "stored": stored,
        "total": total_to_date,
        "retainage": retainage_percent * total_to_date / DEC_HUNDRED,
        # The flat rate's split of column I; apply_retention_snapshot replaces
        # all three with the engine's figures on a claim it has worked out.
        "retainage_stored": retainage_percent * stored / DEC_HUNDRED,
    }


def _fill_row(
    *,
    line_number: int,
    item_number: str,
    description: str,
    scheduled: Decimal | None,
    previous: Decimal,
    stored: Decimal,
    total: Decimal,
    retainage: Decimal,
    retainage_stored: Decimal,
    currency: str = "",
) -> dict[str, Any]:
    """Assemble one printed G703 row from its columns, already in cents.

    Column E is what is left of column G once D and F are taken off, rather
    than a rounding of its own, so the row a person reads adds up: D + E + F
    is always exactly G. The percent and column H follow the printed G for the
    same reason.

    ``scheduled`` is None only on the row for money no schedule line carries
    (see :data:`OUT_OF_SCHEDULE_SCHEDULED_VALUE`). The percent and column H
    are then None as well, since there is nothing to measure them against. A
    schedule line whose value is zero is a different thing and keeps printing
    its zero C, zero percent and its balance.
    """
    if scheduled is None:
        percent: Decimal | None = None
        balance: Decimal | None = None
    else:
        scheduled = _q(scheduled, currency)
        percent = _q(total / scheduled * DEC_HUNDRED) if scheduled > DEC_ZERO else DEC_ZERO
        balance = scheduled - total
    return {
        "line_number": line_number,
        "item_number": item_number,
        "description": description,
        "scheduled_value": scheduled,
        "previous_value": previous,
        "this_period_value": total - previous - stored,
        "materials_stored": stored,
        "total_completed_stored": total,
        "percent_complete": percent,
        "balance_to_finish": balance,
        "retainage": retainage,
        "retainage_completed_work": retainage - retainage_stored,
        "retainage_stored_materials": retainage_stored,
    }


def bills_without_schedule(claim: Any, claim_lines: list[Any]) -> bool:
    """Whether this claim's own figures go on a single cost-of-work row.

    A claim carrying a gross with no lines behind it is cost-plus or time and
    materials billing actual cost: there is no schedule of values to roll up,
    and rolling the contract's lines up anyway prints zeros on a claim owed its
    net in full. The shape of the claim decides it, not the contract type, and
    that is deliberate: a GMP or design-build claim generated with no lines
    prints the same zeros, and a check on cost_plus and tm would have left it
    printing them.

    Lives here, beside the sheet it decides the shape of, because the figures
    frozen onto a claim at certification and the figures the sheet prints have
    to agree; two copies of this question are two answers waiting to diverge.
    """
    return not claim_lines and Decimal(str(getattr(claim, "gross_amount", None) or 0)) != DEC_ZERO


def sheet_sov_lines(
    contract_lines: list[Any],
    claim_lines_by_contract_line: dict[Any, Any],
    prior_by_line: dict[Any, Decimal],
) -> list[Any]:
    """The schedule-of-values lines a continuation sheet lists.

    Roll-up rows are the sum of their children, so listing one beside its
    children counts the job twice down column C and prints a parent at 0%
    complete against the whole contract. The generators never bill a parent;
    one that carries a claim line or a prior value was billed by hand, and
    dropping it would take that money off the sheet while the claim still
    holds it, so it stays.
    """
    parent_ids = {ln.parent_line_id for ln in contract_lines if ln.parent_line_id is not None}
    return [
        ln
        for ln in contract_lines
        if ln.id not in parent_ids or ln.id in claim_lines_by_contract_line or prior_by_line.get(ln.id)
    ]


#: Column C on the row carrying work billed outside the schedule of values.
#:
#: That money has no scheduled value of its own: either nobody planned a line
#: for it, or the lines that were planned had no room left to hold it. So
#: column C on that row is None, and :func:`_fill_row` then leaves the two
#: cells measured against C, the percent and column H, as None too. Every
#: reader prints the three as empty cells.
#:
#: An empty cell says there is no answer; a zero says the answer is zero. The
#: row used to carry a zero here as a placeholder, which printed a percent of
#: 0 against a non-zero G and a column H of minus G, two answers to a question
#: the row cannot be asked. Column G still carries the money, and D, E, F and
#: I are what they were.
#:
#: The printed totals row adds up only the cells that have an answer. Its C
#: total is unchanged, because this row used to add a zero. Its H total is the
#: balance left on the schedule lines, which is this row's G higher than the
#: placeholder printed, so on a sheet carrying this row the H total is no
#: longer the C total less the G total. That is accepted, as is column C not
#: tying to the contract sum on a contract billed both ways.
OUT_OF_SCHEDULE_SCHEDULED_VALUE: Decimal | None = None

#: Column A on that row. Empty rather than borrowed: the cost-of-work row
#: prints the contract's own code, and a reader has to be able to tell the
#: two apart, which is the ambiguity this row exists to remove.
OUT_OF_SCHEDULE_ITEM_NUMBER = ""


def build_g703(
    contract_lines: list[Any],
    claim_lines_by_contract_line: dict[Any, Any],
    *,
    retainage_percent: Decimal,
    prior_by_line: dict[Any, Decimal] | None = None,
    prior_without_schedule: Decimal = DEC_ZERO,
    out_of_schedule_retainage: Decimal | None = None,
    out_of_schedule_label: str = "",
    currency: str = "",
) -> list[dict[str, Any]]:
    """Build the full G703 continuation sheet, one row per SoV line.

    ``prior_by_line`` is what the earlier claims billed per SoV line, column D
    for a line this claim does not bill.

    ``prior_without_schedule`` is what earlier claims billed that no schedule
    line carries. It gets a row of its own because column D here is assembled
    from claim lines, so money with no line behind it is invisible to the
    column while remaining visible on line 7, and line 8 then subtracts a
    certificate the columns never added. The row carries the figure in column
    D and its share of retainage, so line 4 and line 5 both see it, and
    None in column C, the percent and column H, which have no answer on it;
    ``out_of_schedule_label`` is its description, resolved by the caller
    because this module is pure and holds no strings.

    Two different things arrive here and the row has to be honest about both.
    An earlier claim may have had no lines at all, billed from cost on a
    contract that can bill either way. Or there was a schedule and the claim
    outran it, and the remainder its gross could not be placed against is
    money no line carries either. Do not describe this row as work billed
    without a schedule: that is true of the first and false of the second.

    Its retainage is ``out_of_schedule_retainage``, what the caller worked
    out those earlier claims actually held on that money less its share of
    any release. The certificate always passes it. Without it the row falls
    back to this sheet's ``retainage_percent``, which equals what those
    claims held only while the rate has not moved: a ladder or an edited
    contract rate makes the two differ, and a release could never reach it.

    The columns are rounded to cents across the whole sheet rather than row by
    row, so the sheet adds up to the same figures the claim itself holds.
    Column G is the anchor, because it is what G702 line 4 and the printed
    totals row read and what column H and the percent are measured against;
    column I is rounded the same way. A row keeps its own column D and F to
    the cent and takes column E as the remainder of G, so every row reads
    D + E + F = G.
    """
    prior = prior_by_line or {}
    # Any rather than Decimal: the out-of-schedule row appended below has no
    # column C, and says so with None.
    exact: list[dict[str, Any]] = [
        _exact_columns(
            cl,
            claim_lines_by_contract_line.get(getattr(cl, "id", None)),
            retainage_percent=retainage_percent,
            previous_when_unbilled=prior.get(getattr(cl, "id", None), DEC_ZERO),
        )
        for cl in contract_lines
    ]
    captions = [
        (_item_number(cl, idx), getattr(cl, "description", "") or "") for idx, cl in enumerate(contract_lines, start=1)
    ]

    outside = _dec(prior_without_schedule)
    if outside > DEC_ZERO:
        # Appended before the cent allocation rather than after, so this row
        # is rounded with the rest of the column and the sheet still totals
        # to the figures the claim holds.
        exact.append(
            {
                "scheduled": OUT_OF_SCHEDULE_SCHEDULED_VALUE,
                "previous": outside,
                "this_period": DEC_ZERO,
                "stored": DEC_ZERO,
                "total": outside,
                "retainage": (
                    retainage_percent * outside / DEC_HUNDRED
                    if out_of_schedule_retainage is None
                    else _dec(out_of_schedule_retainage)
                ),
                "retainage_stored": DEC_ZERO,
            }
        )
        captions.append((OUT_OF_SCHEDULE_ITEM_NUMBER, out_of_schedule_label))

    # Column C is rounded as a column too. Lines may hold fractions of a cent
    # (quantity times rate), and rounding each alone printed a schedule a cent
    # away from a contract sum it equals exactly. A line already in whole units
    # never moves, and a schedule that really differs still shows it.
    scheduled = iter(
        _allocate_to_cents([c["scheduled"] for c in exact if c["scheduled"] is not None], currency),
    )
    totals = _allocate_to_cents([columns["total"] for columns in exact], currency)
    retainages = _allocate_to_cents([columns["retainage"] for columns in exact], currency)
    stored_retainages = _allocate_to_cents([columns["retainage_stored"] for columns in exact], currency)
    return [
        _fill_row(
            line_number=idx,
            item_number=item_number,
            description=description,
            scheduled=None if columns["scheduled"] is None else next(scheduled),
            previous=_q(columns["previous"], currency),
            stored=_q(columns["stored"], currency),
            total=total,
            retainage=retainage,
            retainage_stored=retainage_stored,
            currency=currency,
        )
        for idx, ((item_number, description), columns, total, retainage, retainage_stored) in enumerate(
            zip(captions, exact, totals, retainages, stored_retainages, strict=True), start=1
        )
    ]


def build_cost_of_work_row(
    *,
    item_number: str,
    description: str,
    scheduled: Decimal,
    previous: Decimal,
    this_period: Decimal,
    retainage: Decimal,
    currency: str = "",
) -> dict[str, Any]:
    """The one G703 row for a claim billed without a schedule of values.

    Cost-plus and time-and-material contracts bill actual cost plus a fee, so
    there are no SoV lines behind the claim to roll up and a sheet built from
    the contract's lines prints zeros against a claim that is owed money. What
    has been billed goes on a single row instead, taken from the claim's own
    figures: ``previous`` is what the earlier claims billed, ``this_period``
    the claim's gross and ``retainage`` the retention held to date. Line 4 and
    line 5 of the face are then the claim's own gross and retention, and line
    8 is what it is owed.
    """
    return _fill_row(
        line_number=1,
        item_number=item_number,
        description=description,
        scheduled=scheduled,
        previous=_q(previous, currency),
        stored=DEC_ZERO,
        total=_q(previous, currency) + _q(this_period, currency),
        retainage=_q(retainage, currency),
        retainage_stored=DEC_ZERO,
        currency=currency,
    )


def apply_retention_snapshot(
    rows: list[dict[str, Any]],
    contract_lines: list[Any],
    claim_lines_by_contract_line: dict[Any, Any],
    *,
    held: Decimal,
    currency: str = "",
) -> list[dict[str, Any]]:
    """Put the retention engine's column I on the rows of a claim it has worked out.

    ``held`` is the claim's line 5 as stored. A line this claim bills carries
    its own figures (``retention_to_date`` on work, ``retention_stored_to_date``
    on stored materials); what is left of line 5 goes to the lines it does not
    bill, pro rata to their work to date, in cents. Column I therefore adds
    up to line 5 exactly, before and after a release takes it down. Rows are
    changed in place and returned; ``rows`` and ``contract_lines`` are in the
    same order, as :func:`build_g703` builds them.

    The two are walked strictly in step, so they have to be the same length.
    Pass the schedule rows only. A row with no contract line behind it has
    nothing to pair with and raises here, and it would in any case be read as
    a line this claim did not bill and drawn a pro rata share of what is left
    of line 5, losing the column I :func:`build_g703` rounded for it, which is
    money the certificate then pays out on line 8.

    ``held`` measures the schedule and nothing else: the engine takes
    ``before + max(required - before, 0) - released``, floored at zero, with
    all three on schedule lines. Retention an earlier claim held on money no
    line of its own carries, and that money's share of the releases, are left
    out of it and printed on the out-of-schedule row instead. It used to take
    ``before`` over every prior claim, so such a month ratcheted into ``held``
    and this function spread it over the schedule rows while that row
    printed it again.
    """
    work: dict[int, Decimal] = {}
    stored: dict[int, Decimal] = {}
    unbilled: dict[int, Decimal] = {}
    for index, (row, contract_line) in enumerate(zip(rows, contract_lines, strict=True)):
        claim_line = claim_lines_by_contract_line.get(getattr(contract_line, "id", None))
        if claim_line is not None and getattr(claim_line, "retention_to_date", None) is not None:
            work[index] = _dec(claim_line.retention_to_date)
            stored[index] = _dec(getattr(claim_line, "retention_stored_to_date", None))
        else:
            unbilled[index] = _dec(row["previous_value"]) + _dec(row["this_period_value"])
    # Round the snapshot as a column, not each component independently:
    # two 0.60 snapshots in a zero-decimal currency represent one unit.
    entries = [(work, key) for key in work] + [(stored, key) for key in stored]
    rounded = _allocate_to_cents([mapping[key] for mapping, key in entries], currency)
    for (mapping, key), value in zip(entries, rounded, strict=True):
        mapping[key] = value
    rest = _q(_dec(held), currency) - sum(work.values(), DEC_ZERO) - sum(stored.values(), DEC_ZERO)
    if unbilled and rest > DEC_ZERO and any(weight > DEC_ZERO for weight in unbilled.values()):
        positive = {key: value for key, value in unbilled.items() if value > DEC_ZERO}
        weight_sum = sum(positive.values(), DEC_ZERO)
        shares = _allocate_to_cents([rest * value / weight_sum for value in positive.values()], currency)
        work.update(zip(positive, shares, strict=True))
    for index, row in enumerate(rows):
        on_work = work.get(index, DEC_ZERO)
        on_stored = stored.get(index, DEC_ZERO)
        row["retainage_completed_work"] = _q(on_work, currency)
        row["retainage_stored_materials"] = _q(on_stored, currency)
        row["retainage"] = _q(on_work + on_stored, currency)
    return rows


def build_g702_summary(
    g703_rows: list[dict[str, Any]],
    *,
    original_contract_sum: Decimal,
    change_orders_net: Decimal = DEC_ZERO,
    previous_certificates_total: Decimal = DEC_ZERO,
    previous_certificates_basis: str | None = None,
    currency: str = "",
) -> dict[str, Any]:
    """Roll the G703 rows into the G702 summary (the certificate face).

    Implements the standard G702 line numbering:

    * 1  original contract sum
    * 2  net change by change orders
    * 3  contract sum to date (= 1 + 2)
    * 4  total completed and stored to date (sum of G703 column G)
    * 5  retainage (sum of G703 column I), split into 5a on completed
      work and 5b on stored material
    * 6  total earned less retainage (= 4 - 5)
    * 7  less previous certificates for payment
    * 8  current payment due (= 6 - 7, floored at zero)
    * 9  balance to finish including retainage (= 3 - 6)

    Pure roll-up over already-built G703 rows; all ``Decimal``.
    ``previous_certificates_basis`` says where line 7 came from, for example
    ``"reconstructed"`` when the caller rebuilt it from the prior claims'
    stored gross and retention, and is passed through so a reader of the
    figure can tell an exact line 7 from a rebuilt one.
    """
    # Dependent cells must use the same rounded operands the reader sees.
    original_contract_sum = _q(original_contract_sum, currency)
    change_orders_net = _q(change_orders_net, currency)
    previous_certificates_total = _q(previous_certificates_total, currency)
    contract_sum_to_date = original_contract_sum + change_orders_net
    total_completed_stored = sum((_dec(r["total_completed_stored"]) for r in g703_rows), DEC_ZERO)
    total_retainage = sum((_dec(r["retainage"]) for r in g703_rows), DEC_ZERO)
    retainage_stored = sum((_dec(r.get("retainage_stored_materials")) for r in g703_rows), DEC_ZERO)
    total_earned_less_retainage = total_completed_stored - total_retainage
    current_payment_due = total_earned_less_retainage - previous_certificates_total
    if current_payment_due < DEC_ZERO:
        current_payment_due = DEC_ZERO
    balance_to_finish = contract_sum_to_date - total_earned_less_retainage
    schedule_total = sum((_dec(r.get("scheduled_value")) for r in g703_rows), DEC_ZERO)

    return {
        "original_contract_sum": _q(original_contract_sum, currency),
        "change_orders_net": _q(change_orders_net, currency),
        "contract_sum_to_date": _q(contract_sum_to_date, currency),
        "total_completed_stored": _q(total_completed_stored, currency),
        "retainage": _q(total_retainage, currency),
        "retainage_completed_work": _q(total_retainage - retainage_stored, currency),
        "retainage_stored_materials": _q(retainage_stored, currency),
        "total_earned_less_retainage": _q(total_earned_less_retainage, currency),
        "previous_certificates_total": _q(previous_certificates_total, currency),
        "previous_certificates_basis": previous_certificates_basis,
        "current_payment_due": _q(current_payment_due, currency),
        "balance_to_finish": _q(balance_to_finish, currency),
        "schedule_of_values_total": _q(schedule_total, currency),
        "schedule_difference": _q(schedule_total - contract_sum_to_date, currency),
    }


def build_change_summary(
    changes: list[tuple[Decimal, date | None]],
    *,
    net: Decimal,
    period_from: date | None,
    period_to: date | None,
    currency: str = "",
) -> dict[str, Any]:
    """Split line 2 into additions and deductions by when each change was approved.

    ``changes`` are the approved changes the contract sum carries, as (amount,
    approval date). ``net`` is line 2 itself. Whatever the dated changes do not
    account for, an undated change or a figure typed into the contract terms,
    goes to ``undated``, so the table always adds up to line 2.
    """
    buckets = {name: {"additions": DEC_ZERO, "deductions": DEC_ZERO} for name in _CHANGE_BUCKETS}

    def put(bucket: str, amount: Decimal) -> None:
        buckets[bucket]["additions" if amount >= DEC_ZERO else "deductions"] += abs(amount)

    dated = DEC_ZERO
    for amount, approved_on in changes:
        if approved_on is None or (period_from is None and period_to is None):
            continue
        amount = _q(amount, currency)
        dated += amount
        if period_to is not None and approved_on > period_to:
            put("later", amount)
        elif period_from is not None and approved_on < period_from:
            put("previous", amount)
        else:
            put("this_period", amount)
    put("undated", _q(net, currency) - dated)
    additions = sum((row["additions"] for row in buckets.values()), DEC_ZERO)
    deductions = sum((row["deductions"] for row in buckets.values()), DEC_ZERO)
    return {
        **buckets,
        "additions_total": additions,
        "deductions_total": deductions,
        "net": additions - deductions,
    }
