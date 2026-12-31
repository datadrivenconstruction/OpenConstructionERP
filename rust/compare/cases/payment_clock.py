"""Payment clocks: the applications of a project, the notices on one, the breaches on record."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from kit import Case, World, at_once, removal_cases

TABLES = [
    "oe_payment_clock_event",
    "oe_payment_clock_notice",
    "oe_payment_clock_application",
    "oe_payment_clock_regime",
]
ROOT = "/api/v1/payment-clock"
APPLICATIONS = ROOT + "/applications/"
EVENTS = ROOT + "/events/"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
ID = "c10cc10c-0000-4000-8000-0000000000{:02}"
REGIME, FULL, BARE, PAID, FOREIGN = (ID.format(i) for i in range(5))
NOTICES = ROOT + "/applications/{}/notices"
BASE = {NOTICES.format("{application_id}"): NOTICES.format(FULL)}


async def application(world: World, id: str, project: str, day: int, minutes: int, **values: object) -> None:
    row = {
        "regime_id": REGIME,
        "source_type": "manual",
        "reference": "",
        "application_date": date(2026, 3, day),
        "applied_amount": Decimal("0.00"),
        "currency": "GBP",
        "dates_overridden": False,
        "status": "open",
        "notes": "",
        "created_at": START + timedelta(minutes=minutes),
        "updated_at": START,
    }
    await world.add("oe_payment_clock_application", id=id, project_id=world.projects[project], **{**row, **values})


async def notice(world: World, of: str, day: int, minutes: int, **values: object) -> None:
    row = {
        "notice_type": "payment_notice",
        "issued_at": date(2026, 3, day),
        "currency": "GBP",
        "basis_of_calculation": "",
        "served_by": "",
        "served_to": "",
        "reference": "",
        "created_at": START + timedelta(minutes=minutes),
        "updated_at": START,
    }
    await world.add("oe_payment_clock_notice", application_id=of, **{**row, **values})


async def event(world: World, of: str, minutes: int, **values: object) -> None:
    row = {
        "event_type": "payment_notice_late",
        "severity": "error",
        "rule_id": "PC-1",
        "detected_at": START + timedelta(minutes=minutes),
        "currency": "",
        "consequence": "",
        "detail": "{}",
        "created_at": START,
        "updated_at": START,
    }
    await world.add("oe_payment_clock_event", application_id=of, **{**row, **values})


async def seed(world: World) -> None:
    from app.modules.payment_clock.data import PAYMENT_REGIMES

    for number, regime in enumerate(PAYMENT_REGIMES):
        corrected = {"due_date_days": 99, "notes": "corrected"} if number in (0, 3) else {}
        await world.add("oe_payment_clock_regime", **{**regime, **corrected}, created_at=START, updated_at=START)
    await world.add(
        "oe_payment_clock_regime",
        id=REGIME,
        code="compare_regime",
        jurisdiction="Compare & Land",
        country_code="",
        statute="An Act",
        statute_reference="",
        due_date_basis="application_date",
        due_date_days=17,
        due_date_day_basis="calendar",
        payment_notice_basis="due_date",
        payment_notice_days=5,
        payment_notice_day_basis="calendar",
        final_date_basis="due_date",
        final_date_days=14,
        final_date_day_basis="calendar",
        pay_less_day_basis="calendar",
        no_notice_effect="none",
        interest_basis="contract",
        interest_reference_rate="",
        interest_statute="",
        notes="",
        private_scope_rule="",
        early_claim_counts_from_billing_date=False,
        conditional_payment_void=False,
        created_at=START,
        updated_at=START,
    )
    dates = {
        "period_start": date(2026, 2, 1),
        "period_end": date(2026, 2, 28),
        "due_date": date(2026, 3, 18),
        "payment_notice_deadline": date(2026, 3, 23),
        "pay_less_deadline": date(2026, 3, 25),
        "final_date": date(2026, 4, 1),
    }
    await application(
        world,
        FULL,
        "shared",
        1,
        1,
        **dates,
        source_type="progress_claim",
        source_id=ID.format(80),
        reference="№ 7 “März”",
        applied_amount=Decimal("1234567890123456.70"),
        dates_overridden=True,
        notes="a\nb",
    )
    await application(world, BARE, "shared", 2, 2)
    paid = {"status": "paid", "paid_at": date(2026, 4, 2), "paid_amount": Decimal("100.00")}
    await application(world, PAID, "shared", 2, 3, **paid, final_date=date(2026, 3, 20))
    await application(world, FOREIGN, "foreign", 2, 3, final_date=date(2026, 3, 20))
    await notice(world, FULL, 20, 1, notified_amount=Decimal("0.00"), basis_of_calculation="50 % of 2.1", served_by="A")
    await notice(world, FULL, 19, 2, notice_type="pay_less", served_to="Ω", reference="N-2", currency="")
    await notice(world, FULL, 19, 1)
    await notice(world, FOREIGN, 19, 1)
    detail = json.dumps({"deadline": "2026-03-23", "days": 3, "share": 0.5, "ü": [None, True]})
    late = {"deadline_date": date(2026, 3, 23), "days_late": 3, "amount": Decimal("10.50"), "currency": "GBP"}
    await event(world, FULL, 1, **late, detail=detail, consequence="Payable in full")
    await event(world, BARE, 2, event_type="payment_overdue", severity="warning")
    await event(world, FOREIGN, 3)
    for number in range(1000):
        id = ID.replace("c10cc10c", f"{number:08x}").format(9)
        await application(world, id, "foreign", 1 + number % 28, number, reference=f"R-{number}")
        await event(world, id, -number)
    world.objects |= {"application_id_shared": FULL, "application_id_foreign": FOREIGN}
    for number, place in enumerate(("own", "company", "archived"), 40):
        world.objects[f"application_id_{place}"] = ID.format(number)
        await application(world, ID.format(number), place, 2, number)


EMPTY = [
    Case("no applications", APPLICATIONS + "?project_id={shared}", check=lambda body: body == []),
    Case("no events", EVENTS + "?project_id={shared}", check=lambda body: body == []),
]

CASES = [
    Case(
        "the applications",
        APPLICATIONS + "?project_id={shared}",
        check=lambda body: [row["id"] for row in body] == [PAID, BARE, FULL],
    ),
    Case("the open ones", APPLICATIONS + "?project_id={shared}&status=open", check=lambda body: len(body) == 2),
    Case("an empty status", APPLICATIONS + "?project_id={shared}&status=", check=lambda body: len(body) == 3),
    Case(
        "overdue on a day",
        APPLICATIONS + "?project_id={shared}&overdue_only=true&as_of=2026-04-02",
        check=lambda body: [row["id"] for row in body] == [FULL],
    ),
    Case(
        "not yet overdue",
        APPLICATIONS + "?project_id={shared}&overdue_only=true&as_of=2026-04-01",
        check=lambda body: body == [],
    ),
    Case("a day alone", APPLICATIONS + "?project_id={shared}&as_of=2026-04-01", check=lambda body: len(body) == 3),
    Case("overdue today", APPLICATIONS + "?project_id={shared}&overdue_only=true", by="python"),
    Case("a page", APPLICATIONS + "?project_id={shared}&limit=1&offset=1", check=lambda body: body[0]["id"] == BARE),
    Case("too many", APPLICATIONS + "?project_id={shared}&limit=501", expect=422, by="python"),
    Case("a day that is none", APPLICATIONS + "?project_id={shared}&as_of=2026-02-30", expect=422, by="python"),
    Case("a long status", APPLICATIONS + "?project_id={shared}&status=" + "x" * 25, expect=422, by="python"),
    Case("the applications of another project", APPLICATIONS + "?project_id={foreign}", who="ben"),
    Case(
        "the notices",
        NOTICES.format(FULL),
        check=lambda body: [row["issued_at"][-2:] for row in body] == ["19", "19", "20"],
    ),
    Case("no notices", NOTICES.format(BARE), check=lambda body: body == []),
    Case("notices of another project", NOTICES.format(FOREIGN), expect=404),
    Case("notices and an administrator", NOTICES.format(FOREIGN), who="admin", check=lambda body: len(body) == 1),
    Case("notices of an unknown application", NOTICES.format(ID.format(99)), expect=404),
    Case("notices of no id", NOTICES.format("x"), expect=400, by="python"),
    Case("the events", EVENTS + "?project_id={shared}", check=lambda body: body[1]["detail"]["share"] == 0.5),
    Case("one kind", EVENTS + "?project_id={shared}&event_type=payment_overdue", check=lambda body: len(body) == 1),
    Case("a page of events", EVENTS + "?project_id={shared}&limit=1&offset=1", check=lambda body: len(body) == 1),
    Case("many events", EVENTS + "?project_id={foreign}&limit=1000", who="ben"),
    Case("too many events", EVENTS + "?project_id={shared}&limit=1001", expect=422, by="python"),
    Case("a long kind", EVENTS + "?project_id={shared}&event_type=" + "x" * 49, expect=422, by="python"),
]


ONE = APPLICATIONS + "{}"
RECORDS = {"DELETE " + APPLICATIONS + "{application_id}": True}
BASE["DELETE " + APPLICATIONS + "{application_id}"] = ONE.format(FULL)
CASES += removal_cases(ONE, FULL, FOREIGN)
CASES.append(at_once(ONE, BARE))
CASES.append(
    Case(
        "a clock without notices closed",
        ONE.format("{application_id_own}"),
        method="DELETE",
        who="lead",
        expect=204,
        leaves={"DELETE oe_payment_clock_application": 1},
    )
)


async def without_a_shipped_regime(world: World) -> None:
    await world.db.execute("DELETE FROM oe_payment_clock_regime WHERE code = 'uk_hgcra'")


RELOAD = ROOT + "/regimes/reload"
CASES += [
    Case("regimes reloaded, a role without the permission", RELOAD, method="POST", who="nobody", expect=403),
    Case(
        "regimes reloaded",
        RELOAD,
        method="POST",
        who="manager",
        check=lambda body: body["created"] == body["unchanged"] == 0 and body["updated"] > 9,
        leaves={"UPDATE oe_payment_clock_regime": 2},
    ),
    Case(
        "regimes reloaded, one is missing",
        RELOAD,
        method="POST",
        who="manager",
        by="python",
        before=without_a_shipped_regime,
        check=lambda body: body["created"] == 1,
    ),
]
