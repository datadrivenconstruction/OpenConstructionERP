# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Hand an already-seeded database the tax rates a later release added.

The defect
----------
``seed.py`` fills ``oe_i18n_tax_config`` only while the table is empty. A rate
added to ``seed_data/tax_configurations.json`` in a later release therefore
never reaches a database that was seeded before it, and no amount of shipping
the corrected file changes that. The file has grown from 70 rows to 81, and the
growth is not cosmetic: eight of the eleven were Canadian provincial rates. An
install seeded before v15.5.0 holds two of the ten sub-national Canadian rows
and gets ``subdivision_unknown`` from
:func:`~app.modules.i18n_foundation.tax_rules.resolve` for the other eight
provinces for the rest of its life, so a Canadian firm on such an install is
quietly missing most of its own provincial rates.

``romania_vat_2025`` is one hand-written instance of this, for one country. This
is the general case for the table.

The question this module is really about
----------------------------------------
Inserting a missing row is trivial. Knowing that it is missing rather than
deleted is not, and getting it wrong is far worse than the defect: a rate the
customer deliberately removed would come back on every boot, for ever, and
nothing they can do inside the product would stop it.

A row that is not on file looks exactly the same in both cases. So the answer
cannot come from looking at the table, and it comes from two places instead.

**One: what this repair has already handed over.** Every delivery is recorded
in :class:`~app.core.data_repairs.DataRepairDelivery`, in the same transaction
as the insert. From the second boot onward the question is settled by a record
rather than by inference - a key that was delivered is never delivered again,
whether or not the row is still there. Deleting a rate this repair gave you is
therefore permanent, which is the property that matters.

**Two: how old this database's seed is.** That is the only thing available on
the first boot, and here it is not a guess, because the seeder is
all-or-nothing. Every shipped row on an install was written by one seed
transaction over an empty table, so they all carry one ``created_at``, and that
timestamp says which seed file this install was built from. If the install was
seeded before the release that added a rate, the file it was seeded from did
not contain that rate, so it was never delivered. That is a proof rather than a
heuristic, and it is the reason this module can exist at all.

The residual gaps, stated rather than glossed
---------------------------------------------
Both are misses, never resurrections, and that asymmetry is deliberate: every
uncertainty resolves to "leave it alone".

* A database that still holds rows, but none of the originally seeded ones, has
  no timestamp to read, so nothing is delivered to it. Logged, and it stays
  broken until somebody adds the rates by hand.

  A table emptied completely is a different database and not a gap at all.
  ``_seed_tax_configurations`` fills this table whenever it is empty, so an
  empty table means the rows are about to be written rather than that they are
  missing - and on a first boot that is the ordinary state when this runs,
  because the repair registry runs well ahead of ``seed_i18n_data`` in
  ``app.main``. This repair is for an already-seeded database and declines to
  say anything about one it can see has not been seeded, silently: the sentence
  above, printed to somebody five minutes into their first install, tells them
  to do by hand what the boot is about to do for them.
* A fresh install of an OLD build, made after the rate shipped, reads as too
  young and is skipped. Rare - it needs somebody to install a superseded
  release for the first time - and the cost is that a fix does not arrive,
  which is where this module started.
* A database that filled the gap itself keeps its own rate and is given
  nothing. See below; that one is refused rather than merely missed.

Additive on the table is not additive on the answer
---------------------------------------------------
The population this repair serves is the one whose provinces have had no rate
for a year, so some of them will have typed the rate in themselves, under their
own tax code. Their row and ours are different rate lines, so the line is
absent, so on the reading above the rate is owed - and delivering it would be a
second rate charged on the same province, or a second country-wide rate with
nothing to say which of the two is the standard one, which is a country that
stops pricing at all rather than one that prices wrongly.

So the unit of absence is the rate line but the unit of delivery is the
jurisdiction: a line is only handed over into a province, or a country-wide
slot, that holds nothing in force today. That is a decision about whether to
write rather than a second kind of write, so the repair stays additive.

A refusal is logged and no delivery is recorded, because the line is still
owed. If the collision is ever cleared the next boot delivers it.

Delivered a rate at a time, not a row at a time
-----------------------------------------------
The unit is ``(country_code, tax_code)``, a rate line rather than one row of
one, and both halves of that matter.

An install that holds no row at all for a rate line has never had that
jurisdiction's rate, and giving it the shipped rows - including a closed
historical window, if the file ships one - is purely additive. An install that
holds *any* row for the line has the line, and this repair leaves it alone even
if the file has since grown a second window for it: a new window on an existing
rate is a rate that changed, which is a ``superseded`` repair that has to close
the old window as it opens the new one. Doing that here would be exactly the
retroactive rewrite the registry's natures exist to keep apart, so it is
refused rather than approximated.

One shipped rate is on that side of the line today and it is worth naming
rather than leaving as an artefact. Nova Scotia cut its harmonised rate from
15 % to 14 % on 2025-04-01, and the file carries both windows. An install
seeded before v15.5.0 already holds the 15 % row, so the line reads as present
and the 14 % row is not delivered here. That is not a gap any more:
:mod:`app.modules.i18n_foundation.tax_window_supersede` closes the open window
and inserts the rate that replaced it, which is the ``superseded`` shape this
module is forbidden to take. Its population is derived from the same seed file,
so the division between the two is a property of the data rather than a list
either of them keeps: a rate line absent from a database belongs here, and a
rate line present at a superseded rate belongs there.

What was deliberately not generalised
-------------------------------------
Fifty-nine seed functions across forty-two files carry the same early return,
but almost all of them seed a demo project, where seeding once is the intended
behaviour and a later addition is meant for the next demo rather than for this
one. Five of them seed shipped reference data out of a data file: the three in
``i18n_foundation/seed.py`` and the two in ``app/scripts/seed_starter.py``.

Only tax rates got a reconciler, and the reason is the delete question rather
than effort. Every safety argument above rests on the identity of a row being
stable and meaningful - a tax line is one rate for one jurisdiction, and a
customer deleting one is making a statement about their business. A starter
cost item or a country row has no such identity: they are edited, renamed and
re-coded in normal use, so "absent" there does not mean what it means here, and
a reconciler could not tell a deleted row from a renamed one at all. Countries
and work calendars have the same defect and it is genuinely open; a country
missing from an old install is a real gap. Filling it needs a decision about
what identifies a row that people edit, and that decision is not this module's
to make.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.data_repairs import delivered_keys, record_deliveries
from app.modules.i18n_foundation.models import SUBNATIONAL_COMBINATIONS, TaxConfiguration
from app.modules.i18n_foundation.seed import load_tax_seed_rows, tax_configuration_from_seed_row
from app.modules.i18n_foundation.tax_rules import TaxRateRow, TaxRuleError, active_rows, resolve, row_from_orm

logger = logging.getLogger(__name__)

#: The id this repair is registered and recorded under. Deliveries are keyed on
#: it, so it can never be renamed: the rows already in the field carry it.
REPAIR_ID: Final = "tax_seed_reconcile"

#: A rate line: one tax code in one country. See the module docstring for why
#: reconciliation happens a line at a time rather than a row at a time.
RateLine = tuple[str, str]

#: When each rate line the seed file gained after its first release became
#: available, as the UTC date on which the commit that added it landed. An
#: install whose tax table was seeded before this date cannot have received the
#: line, because the file it was seeded from did not contain it yet.
#:
#: The date is the commit's, deliberately taken as midnight rather than as the
#: commit time: an install seeded earlier that same day is then read as too
#: young and skipped, which costs a fix rather than risking a resurrection.
#:
#: A line added between two releases takes the date of the release that ships
#: it, not of its commit: an install of the previous release seeded after the
#: commit came from a file without the line, and a commit date would read it as
#: one that already had the line and deleted it.
#:
#: Adding a line to ``tax_configurations.json`` means adding it here too.
#: ``tests/unit/test_tax_seed_reconcile_covers_the_seed_file.py`` refuses a
#: seed file whose lines are not all accounted for, so this is a gate rather
#: than a convention.
LINE_FIRST_SHIPPED: Final[dict[RateLine, str]] = {
    # Canada's remaining provincial rates, v15.5.0.
    ("CA", "HST_NB"): "2026-08-23",
    ("CA", "HST_NL"): "2026-08-23",
    ("CA", "HST_PE"): "2026-08-23",
    ("CA", "PST_BC"): "2026-08-23",
    ("CA", "PST_SK"): "2026-08-23",
    ("CA", "QST_QC"): "2026-08-23",
    ("CA", "RST_MB"): "2026-08-23",
    # Nigeria, v15.6.0.
    ("NG", "VAT"): "2026-08-24",
    # Kuwait and Qatar. Both signed the 2016 GCC VAT framework and neither has
    # implemented it: the UAE and Saudi Arabia started in 2018, Bahrain in 2019
    # and Oman in 2021, while these two have repeatedly deferred. So the rate is
    # zero, and it is zero because somebody established it rather than because
    # nobody looked - which is the whole reason the rows exist. They are
    # deliverable rather than anchoring because an install seeded before them
    # holds no Gulf rate of its own and would otherwise price a Kuwaiti bill off
    # the shared regional stack for the life of the install.
    ("KW", "NONE"): "2026-09-02",
    ("QA", "NONE"): "2026-09-02",
    # Greece, with the Greek country pack. Until then a Greek bill was charged
    # the 24 on the GR region line, which is the right number read from the
    # wrong table: an install seeded before these rows has no dated Greek rate
    # at all, so a bill dated before a rate change could not be priced at the
    # rate in force on its date. Standard 24 since 1 June 2016, reduced 13 and
    # super-reduced 6 (Ν. 5144/2024 art. 26).
    ("GR", "FPA"): "2026-09-27",
    ("GR", "FPA_RED"): "2026-09-27",
    ("GR", "FPA_SRED"): "2026-09-27",
    # Croatia's two reduced rates and its zero rate. The seed carried only the
    # 25 % standard rate, so a Croatian contractor typed the others by hand.
    # Each rate is its own line, the way India's GST bands are, because the
    # reconciler and the supersede repair key on the code: two open rows under
    # one code would read as two windows of one rate.
    ("HR", "PDV_13"): "2026-09-27",
    ("HR", "PDV_5"): "2026-09-27",
    ("HR", "PDV_0"): "2026-09-27",
    # Ireland's second reduced rate and its zero rate, and Hungary's two
    # reduced rates. The seed carried only Ireland's 23 % and 13.5 % and only
    # Hungary's 27 %, so a 9 % Irish supply or a 5 % Hungarian new-home sale
    # had no rate to pick. Tiers, delivered the Croatian way: each beside the
    # standard rate the install already holds, never instead of it.
    #
    # Ireland, Revenue "Current VAT rates" (read 2026-10-04): standard 23,
    # reduced 13.5, second reduced 9. The 9 % rate has existed since
    # 2011-07-01 and the zero rate since VAT itself, 1972-11-01.
    # Hungary: 5 % since EU accession on 2004-01-01 and 18 % since
    # 2009-07-01, both unchanged beside the 27 % standard rate.
    ("IE", "VAT_RED_9"): "2026-10-04",
    ("IE", "VAT_ZERO"): "2026-10-04",
    ("HU", "AFA_18"): "2026-10-04",
    ("HU", "AFA_5"): "2026-10-04",
    # Türkiye's list (I) tier beside the 20 % general and the 10 % list (II)
    # rates the seed already held, so a line taxed at the lowest tier has a
    # rate to pick. Delivered as a tier, beside the standard rate and never
    # instead of it.
    #
    # Cumhurbaşkanı Kararı 7346 (Resmî Gazete 2023-07-07, no. 32241) raised the
    # general and the list (II) rate from 2023-07-10 and left list (I) where it
    # was. The row therefore opens on the window the other two Turkish rows
    # share, not on the older date the tier itself goes back to: the seed
    # carries no Turkish row before that window, and one tier reaching further
    # back than the standard rate would answer a date the country has no
    # standard rate on file for. The decree's body is published as a scanned
    # image, so the values rest on two professional summaries of it rather
    # than on the text itself.
    ("TR", "KDV_1"): "2026-10-10",
    # Spain's super-reduced tier (Ley 37/1992, art. 91.Dos,
    # https://www.boe.es/buscar/act.php?id=BOE-A-1992-28740). It opens on the
    # window the other two Spanish rows share, for the reason given above for
    # the Turkish tier.
    ("ES", "IVA_SRED"): "2026-10-10",
    # Egypt: the standard rate with its 2016/2017 window, and the construction
    # line whose 5 percent schedule tax ended on 2025-07-17 when Law No. 157
    # of 2025 moved contracting works to the standard rate.
    ("EG", "VAT"): "2026-10-19",
    ("EG", "VAT_CONSTR"): "2026-10-19",
    # Poland's 5 % rate and its zero rate beside the 23 % and 8 % the seed
    # already held, so a 5 % supply or an export has a rate to pick. Both
    # open on 2011-01-01 with the other two Polish rows, for the reason given
    # above for the Turkish tier (VAT Act art. 41 ust. 2a and 146ef, read
    # 2026-10-19 in secondary sources quoting it).
    ("PL", "VAT_5"): "2026-10-19",
    ("PL", "VAT_ZERO"): "2026-10-19",
    # Pakistan: the federal sales tax on goods, 18 percent since 2023 (FBR Circular 01 of 2023), and the
    # standard rate of the three provincial sales taxes on services that the pack covers.
    ("PK", "GST"): "2026-10-23",
    ("PK", "PRA_ST"): "2026-10-23",
    ("PK", "SRB_ST"): "2026-10-23",
    ("PK", "KPRA_ST"): "2026-10-23",
    # Peru's IGV, 16 percent plus the 2 percent municipal promotion tax, at 18
    # percent since 2011-03-01 (Ley 29666).
    ("PE", "IGV"): "2026-10-22",
    # Senegal's TVA, 18 percent standard and 10 percent reduced, since 2013.
    ("SN", "TVA"): "2026-12-15",
    ("SN", "TVA_RED"): "2026-12-15",
    # Indonesia's PPN: 12 percent on a DPP of 11/12, and the full-base luxury rate.
    ("ID", "PPN"): "2026-12-20",
    ("ID", "PPN_LUX"): "2026-12-20",
}

#: Rate lines another repair owns. Two repairs writing one line would each see
#: the other's row and behave differently depending on which ran first, which
#: is a bug that only appears once somebody reorders a registry.
#:
#: Romania's reformed rates are inserted by
#: :func:`~app.modules.i18n_foundation.romania_vat.repair_romanian_vat_rates`,
#: which cannot be replaced by this module: the reform superseded the 19 % rate
#: rather than adding beside it, so the old window has to be closed as the new
#: one opens, and this repair is forbidden to touch an existing row.
REPAIRED_ELSEWHERE: Final[frozenset[RateLine]] = frozenset(
    {
        ("RO", "TVA"),
        ("RO", "TVA_RED"),
    }
)


def anchor_lines() -> frozenset[RateLine]:
    """The rate lines whose ``created_at`` dates this database's seed.

    These have shipped since the seed file's first release, so an install
    carrying one proves nothing about *which* file it was seeded from - only
    that it was seeded, and when. The set is derived rather than written out:
    everything the file ships, less the lines added later and the lines another
    repair writes.

    Both exclusions are load-bearing rather than tidy. A line added later is
    absent from exactly the installs being dated. And ``romania_vat_2025``
    inserts Romanian rows on the boot path with a ``created_at`` of now, so a
    Romanian row left in this set would date every upgraded install to the day
    of its upgrade and make all of them look too young to receive anything.
    """
    shipped = {(row["country_code"], row["tax_code"]) for row in load_tax_seed_rows()}
    return frozenset(shipped - set(LINE_FIRST_SHIPPED) - REPAIRED_ELSEWHERE)


def delivery_key(line: RateLine) -> str:
    """The stable spelling of a rate line in the delivery record.

    Written into ``oe_data_repair_delivery`` and read back on every boot, so
    the format is permanent: changing it would make every past delivery
    invisible and re-deliver rows customers have since deleted.
    """
    country, tax_code = line
    return f"{country}/{tax_code}"


def _shipped_by_line() -> dict[RateLine, list[dict]]:
    """The seed file grouped into rate lines, each keeping the file's order."""
    grouped: dict[RateLine, list[dict]] = {}
    for row in load_tax_seed_rows():
        grouped.setdefault((row["country_code"], row["tax_code"]), []).append(row)
    return grouped


def _first_shipped(line: RateLine) -> datetime:
    """The instant from which a seed file could have carried this rate line."""
    return datetime.fromisoformat(LINE_FIRST_SHIPPED[line]).replace(tzinfo=UTC)


async def _read_table(session: AsyncSession) -> tuple[list[TaxRateRow], set[RateLine], datetime | None]:
    """Everything on file, which rate lines it covers, and when it was seeded.

    One pass over the whole table, in Python. It is a catalogue - eighty-one
    shipped rows plus whatever the deployment added - and the alternative is a
    row-value ``IN`` over the seventy anchoring lines, which is a dialect
    question this does not need to have.

    The seed instant is the oldest ``created_at`` among the anchoring lines
    from :func:`anchor_lines`. Anchoring rows can only have been written by the
    seeder, in one transaction over an empty table, so they all carry one
    instant and any of them dates the seed.

    Oldest rather than newest, and the difference only shows on a database
    where somebody deleted a shipped rate and later re-created it by hand. That
    row's timestamp is not evidence about the seed, and being a later date it
    is past every ship date in :data:`LINE_FIRST_SHIPPED`, so taking the newest
    would let one such row withhold every remaining delivery for the life of
    the install. The oldest surviving anchor is the one still likely to be the
    seeder's own.

    It costs nothing in safety, which is the part worth checking rather than
    asserting. If a line was in the file this database was seeded from, the
    seeder wrote it, so the seed happened at or after that line shipped; the
    oldest anchor is the seed instant itself while any original row survives,
    and where none survives it can only be later still. Either way it is on or
    after the ship date, and the line is left alone. No row can predate the
    table, so there is no third case.

    Args:
        session: An open session.

    Returns:
        Every row flattened for the resolver, the rate lines on file, and the
        seed instant - or None for the last when no anchoring row is left, in
        which case nothing may be delivered.
    """
    anchors = anchor_lines()
    configs = (await session.execute(select(TaxConfiguration))).scalars().all()

    rows: list[TaxRateRow] = []
    on_file: set[RateLine] = set()
    seeded_at: datetime | None = None
    for config in configs:
        rows.append(row_from_orm(config))
        if config.tax_code is None:
            # A row with no tax code belongs to no rate line, so it can neither
            # be reconciled nor stand in the way of one. It still counts as
            # data in force, which is why it goes into ``rows`` regardless.
            continue
        line = (config.country_code, config.tax_code)
        on_file.add(line)
        created_at = config.created_at
        if line not in anchors or created_at is None:
            continue
        moment = created_at if created_at.tzinfo is not None else created_at.replace(tzinfo=UTC)
        if seeded_at is None or moment < seeded_at:
            seeded_at = moment

    return rows, on_file, seeded_at


def _claimed_jurisdictions(rows: Sequence[TaxRateRow]) -> set[str | None]:
    """Which slots a set of rows already fills, ``None`` being the country-wide one.

    A rate line is only ever delivered into an empty slot, and the slot is the
    jurisdiction rather than the tax code: two rows for one province under
    different codes are two rates charged at once, and the customer's own code
    is not one this repair would recognise.

    A sub-national row with no subdivision fills nothing. It is the unlabelled
    shape :mod:`~app.modules.i18n_foundation.tax_subdivision_repair` exists
    for, it already makes every province in its country unanswerable, and
    treating it as a claim on one province would be picking a province for it.
    """
    claimed: set[str | None] = set()
    for row in rows:
        if row.combination in SUBNATIONAL_COMBINATIONS:
            if row.subdivision_code:
                claimed.add(row.subdivision_code)
        else:
            claimed.add(None)
    return claimed


def _refusal(
    existing: Sequence[TaxRateRow],
    planned: Sequence[TaxRateRow],
    country: str,
    *,
    held_before: Sequence[TaxRateRow] | None = None,
) -> str:
    """Why this line must not be delivered into this database, or ``""``.

    An addition that is additive on the table can still be destructive on the
    answer, and the case is reachable on an install that typed in its own rates
    because ours never arrived - which is exactly the population this repair
    serves, so it is not hypothetical. A country-wide rate delivered beside the
    customer's own leaves two country-wide rows with nothing to say which is
    the standard one, and the country stops pricing at all; a provincial rate
    delivered beside theirs is charged on top of it. Neither of their rows is
    touched and the table still looks additive, which is what makes this worth
    checking for rather than assuming.

    Delivering only into an empty slot is enough on its own for a rate that
    claims to be the standard one. A jurisdiction with no rate resolves to the
    federal layer or to nothing at all, and neither of those can be turned into
    a worse answer by a valid rate for that jurisdiction.

    A reduced tier is the one exception, and it is the only place this repair
    borrows the second guard :mod:`~app.modules.i18n_foundation.romania_vat`
    carries, the one that resolves the country as it would read afterwards.
    See :func:`_tier_refusal`.
    """
    wanted = _claimed_jurisdictions(planned)
    held = _claimed_jurisdictions(active_rows(existing, country, date.today().isoformat()))
    collisions = wanted & held
    # An empty country-wide slot goes through the tier guard as well: a lone
    # reduced rate there answers as the standard one, so Croatia with its 25 %
    # deleted would start pricing at 13 %.
    if collisions <= {None} and _is_a_reduced_tier(planned):
        return _tier_refusal(existing, planned, country, held_before=held_before)
    if collisions:
        return f"it already has a rate of its own in force for {', '.join(sorted(str(slot) for slot in collisions))}"
    return ""


def jurisdiction_refusal(existing: Sequence[TaxRateRow], planned: Sequence[TaxRateRow], country: str) -> str:
    """Why a whole rate line must not be added beside ``existing``, or ``""``.

    The public face of :func:`_refusal`, for the explicit reference data update
    in :mod:`app.modules.i18n_foundation.reference_data_update`. That pass adds
    absent rate lines too, on an administrator's confirmation rather than at
    boot, and a confirmation does not make a second standard rate for one
    country any less of a broken answer, so it asks the same guard rather than
    carrying its own copy of it.
    """
    return _refusal(existing, planned, country)


def _is_a_reduced_tier(planned: Sequence[TaxRateRow]) -> bool:
    """Whether every planned row is a country-wide rate that does not claim to be the standard one.

    Croatia's 13 %, 5 % and 0 % are the case this exists for. They land in the
    country-wide slot the 25 % standard rate already fills, so the slot rule
    above refused them on every install that holds Croatia at all - which is
    every install, the production one included. A tier is an alternative a
    supply is charged at instead of the standard rate, not a second standard
    rate, so a full slot is not by itself a reason to withhold one.
    """
    return bool(planned) and all(row.combination in ("national", "federal") and not row.is_default for row in planned)


def _answer_on(rows: Sequence[TaxRateRow], country: str, on_date: str) -> tuple[str, str | None]:
    """What the country resolves to on a date, reduced to what a caller prices with.

    Every unanswered status reads as one answer here. An install seeded from
    the old file dates Croatia's 25 % from 2013-03-01, so on 2013-01-01 it has
    no Croatian rate at all (``no_configuration``), and with the 5 % tier on
    file the same day reads ``default_rate_not_in_force``. Both return no
    number, so no bill can be priced differently, and refusing the tier over
    which reason an unanswerable date gives would withhold it for ever.
    """
    try:
        resolution = resolve(rows, country, None, on_date)
    except TaxRuleError as exc:
        return (f"error:{exc.code}", None)
    if not resolution.resolved:
        return ("unresolved", None)
    return (resolution.status, resolution.combined_rate_pct)


def _dates_to_check(rows: Sequence[TaxRateRow], planned: Sequence[TaxRateRow], country: str) -> list[str]:
    """Every date on which the country's answer could differ, inside the planned window.

    The answer is constant between the days a window opens or closes, so the
    days on which one opens, and the day after one closes, stand for every day
    in between. Today is added because it is the answer every new bill reads.
    """
    start = min((row.effective_from or "0001-01-01") for row in planned)
    ends = [row.effective_to for row in planned]
    end = None if any(e is None for e in ends) else max(e for e in ends if e is not None)
    candidates = {start, date.today().isoformat()}
    for row in [*rows, *planned]:
        if row.country_code.strip().upper() != country:
            continue
        if row.effective_from:
            candidates.add(row.effective_from)
        if row.effective_to:
            candidates.add((date.fromisoformat(row.effective_to) + timedelta(days=1)).isoformat())
    return sorted(day for day in candidates if day >= start and (end is None or day <= end))


def _tier_refusal(
    existing: Sequence[TaxRateRow],
    planned: Sequence[TaxRateRow],
    country: str,
    *,
    held_before: Sequence[TaxRateRow] | None = None,
) -> str:
    """Why a reduced tier must not join a filled country-wide slot, or ``""``.

    Two conditions, and both are about the answer rather than the table,
    which is the guard :mod:`~app.modules.i18n_foundation.romania_vat` carries.

    The country has to resolve to the same status and the same rate with the
    tier as without it, on every date the tier is in force. A tier cannot
    change a rate the data states as the default, but it can take one away: a
    lone unflagged row answers as the standard rate, and a second unflagged row
    beside it leaves the resolver unable to name either.

    And the customer must not already carry that rate. A 13 % they typed in
    under their own code is the same tier, and a second 13 % in the list is a
    choice between two identical rates that nobody can tell apart. Only the
    rows on file before this pass count as theirs (``held_before``): Egypt's
    construction line reaches 14 % beside the standard 14 % delivered moments
    earlier, exactly as the seed file ships both to a fresh install.
    """
    start = min((row.effective_from or "0001-01-01") for row in planned)
    held_rates = set()
    for row in existing if held_before is None else held_before:
        if row.country_code.strip().upper() != country or row.combination not in ("national", "federal"):
            continue
        if row.effective_to is not None and row.effective_to < start:
            # A rate that ended before the tier begins is history, not a tier
            # the customer is charging alongside it.
            continue
        try:
            held_rates.add(Decimal(row.rate_pct))
        except (InvalidOperation, TypeError):
            continue
    duplicates = sorted({row.rate_pct for row in planned if Decimal(row.rate_pct) in held_rates})
    if duplicates:
        return f"it already carries a country-wide rate of {', '.join(duplicates)} %"

    projected = [*existing, *planned]
    for day in _dates_to_check(existing, planned, country):
        before = _answer_on(existing, country, day)
        after = _answer_on(projected, country, day)
        if before != after:
            return (
                f"adding it would change what the country resolves to on {day} "
                f"from {before[0]} {before[1]} to {after[0]} {after[1]}"
            )
    return ""


async def reconcile_shipped_tax_rows(session: AsyncSession) -> int:
    """Give this database the shipped rate lines it was seeded too early to get.

    Args:
        session: An open session. The caller commits; the repair registry does.
            The inserts and the delivery records go into this one session on
            purpose, so a boot that writes rows it cannot remember is not a
            reachable state.

    Returns:
        Number of tax rows inserted. Zero on a fresh install, zero on every
        boot after the first that had something to deliver, and zero on an
        install whose seed cannot be dated.

        Deliberately counts rows rather than deliveries: the ledger's
        ``rows_changed`` is read as "how much of the customer's data did this
        boot alter", and bookkeeping in a table of our own is not that.
    """
    shipped = _shipped_by_line()
    candidates = [line for line in LINE_FIRST_SHIPPED if line in shipped and line not in REPAIRED_ELSEWHERE]
    if not candidates:  # pragma: no cover - only reachable on a file with nothing added since release one
        return 0

    already = await delivered_keys(session, REPAIR_ID)
    wanted = [line for line in candidates if delivery_key(line) not in already]
    if not wanted:
        return 0

    existing, on_file, seeded_at = await _read_table(session)
    if not existing:
        # An empty table, which is not the undatable database below but an
        # unseeded one: ``_seed_tax_configurations`` writes the current file
        # whenever this table is empty, so on an empty table every line is
        # already on its way. Warning here would tell a first-time user to add
        # rates by hand minutes before the product adds them.
        #
        # "On its way" rather than "later in this boot", because this repair has
        # two callers. Under ``serve`` the seeder does follow in the same boot,
        # a few minutes behind, which is the first-run case this guard is for.
        # Under ``init-db`` it does not, and the wait is until the next
        # ``serve`` instead. Silence is right either way: what makes the warning
        # false is that the rows are coming, not when.
        #
        # On ``existing`` rather than ``on_file``, which is the same test only
        # by accident: a row with no tax code belongs to no rate line and is
        # left out of ``on_file``, so a table holding only such rows would read
        # as empty here and is a seeded database like any other.
        logger.debug(
            "Tax seed reconcile: the tax table is empty, so this database has not been seeded yet "
            "and the seeder will write the current file later in this boot. Nothing to reconcile."
        )
        return 0

    missing = [line for line in wanted if line not in on_file]
    if not missing:
        return 0

    if seeded_at is None:
        logger.warning(
            "Tax seed reconcile: this database holds none of the rate lines that date a seed, so "
            "when it was seeded cannot be told, so whether it is missing %d shipped rate line(s) or "
            "had them removed cannot be told either. Nothing delivered; the rates have to be added "
            "by hand if they are wanted.",
            len(missing),
        )
        return 0

    inserted = 0
    delivered: list[str] = []
    projected = list(existing)
    for line in missing:
        if seeded_at >= _first_shipped(line):
            # This install was seeded from a file that already carried the
            # line, so the line is absent because somebody removed it. Their
            # decision, and not one a boot-path repair gets to reverse.
            logger.debug(
                "Tax seed reconcile: %s is absent but this database was seeded on %s, after the rate "
                "shipped, so it was removed rather than never delivered. Left alone.",
                delivery_key(line),
                seeded_at.date().isoformat(),
            )
            continue

        # Built here rather than after the guard so that what is measured is
        # exactly what would be written, down to the normalising the seed row
        # goes through on its way into the table.
        objects = [tax_configuration_from_seed_row(row) for row in shipped[line]]
        rows = [row_from_orm(obj) for obj in objects]
        # Against the plan so far, not against the table as read: two lines
        # delivered in one pass can collide with each other as easily as with
        # something already on file.
        refusal = _refusal(projected, rows, line[0], held_before=existing)
        if refusal:
            # No delivery recorded, deliberately. This is "not into this
            # database as it stands", not "handed over", and if the collision
            # is ever cleared the line is still owed.
            logger.warning(
                "Tax seed reconcile: not delivering %s - %s. That rate needs whoever maintains this "
                "database's tax rows, because adding ours beside theirs would change what it charges.",
                delivery_key(line),
                refusal,
            )
            continue

        for obj in objects:
            session.add(obj)
            inserted += 1
        projected.extend(rows)
        delivered.append(delivery_key(line))

    if not delivered:
        return 0

    await session.flush()
    await record_deliveries(session, REPAIR_ID, delivered)
    logger.info(
        "Tax seed reconcile: delivered %d rate line(s) added to the shipped seed after this database "
        "was seeded on %s (%s). They were never on this install; a rate removed here is not restored.",
        len(delivered),
        seeded_at.date().isoformat(),
        ", ".join(sorted(delivered)),
    )
    return inserted
