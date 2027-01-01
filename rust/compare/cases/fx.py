"""Exchange rates: the recorded sets and the currency policy of a project."""

from datetime import UTC, date, datetime
from decimal import Decimal

from kit import Case, World

TABLES = ["oe_fx_policy", "oe_fx_rate_quote", "oe_fx_rate_set"]
SETS = "/api/v1/fx/rate-sets/"
POLICY = "/api/v1/fx/policies/"
#: Rates written every way the answer knows: whole, with six decimals, and too small for six.
RATES = [
    ("IRR", "0.0000123456"),
    ("XAU", "0.8765432109"),
    ("JPY", "171.1234565000"),
    ("BHD", "0.4100000000"),
    ("VND", "0.0000000123"),
    ("CLF", "1.0000005000"),
    ("MGA", "0.0000000000"),
]


async def seed(world: World) -> None:
    for i, (base, source) in enumerate([("EUR", "ecb"), ("EUR", "manual"), ("CHF", "manual"), ("EUR", "seed")]):
        rate_set = await world.add(
            "oe_fx_rate_set",
            base_currency=base,
            source=source,
            rate_date=date(2026, 1, 1 + i),
            fetched_at=datetime(2026, 1, 1 + i, 12, 30, tzinfo=UTC),
            note="Vertragskurs Ü" if i == 1 else "",
            is_locked=i == 1,
        )
        for currency in ["USD", "GBP", "AUD"][: 3 - i]:
            await world.add("oe_fx_rate_quote", rate_set_id=rate_set, currency=currency, rate=Decimal("1.25"))
        world.objects[f"fx_set{i}"] = rate_set
        if i == 0:
            world.objects["rate_set"] = rate_set
            for currency, rate in RATES:
                await world.add("oe_fx_rate_quote", rate_set_id=rate_set, currency=currency, rate=Decimal(rate))
    for project in ("shared", "own", "mine", "company", "foreign", "archived"):
        pinned = project == "shared"
        await world.add(
            "oe_fx_policy",
            project_id=world.projects[project],
            estimating_currency="EUR",
            procurement_currency="USD" if pinned else "EUR",
            reporting_currency="CHF",
            rate_mode="pinned" if pinned else "live",
            pinned_rate_set_id=world.objects["rate_set"] if pinned else None,
            max_rate_age_days=45,
            note="Vertrag §7" if pinned else "",
        )


async def no_policy(world: World) -> None:
    await world.db.execute("DELETE FROM oe_fx_policy WHERE project_id = $1", world.projects["own"])


EMPTY: list[Case] = [Case("no policy", POLICY + "{shared}/", expect=404)]

CASES = [
    Case("all sets", SETS, check=lambda body: body["total"] == 5),
    Case("one base, in small letters", SETS + "?base=chf", check=lambda body: body["total"] == 1),
    Case("one source", SETS + "?source=manual", check=lambda body: body["total"] == 3),
    Case("an empty source", SETS + "?source=", check=lambda body: body["total"] == 5),
    Case("a page", SETS + "?limit=2&offset=1", check=lambda body: len(body["items"]) == 2 and body["total"] == 5),
    Case("no such base", SETS + "?base=JPY", check=lambda body: body["items"] == []),
    Case("too short a base", SETS + "?base=EU", expect=422, by="python"),
    Case("too large a page", SETS + "?limit=201", expect=422, by="python"),
    Case(
        "one set with its rates",
        SETS + "{rate_set}/",
        check=lambda body: (
            (body["rates"]["USD"], body["rates"]["IRR"], body["rates"]["XAU"])
            == ("1.250000", "0.0000123456000000", "0.876543210900")
        ),
    ),
    Case("one set, German", SETS + "{rate_set}/", headers={"Accept-Language": "de"}),
    Case("a pinned policy", POLICY + "{shared}/", check=lambda body: body["pinned_rate_set"]["quote_count"] == 10),
    Case("a live policy", POLICY + "{mine}/", check=lambda body: body["pinned_rate_set"] is None),
    Case("the policy of somebody else", POLICY + "{shared}/", who="stranger", expect=404),
    Case("the policy of an unknown project", POLICY + "{unknown}/", expect=404),
    Case("no such set", SETS + "{nothing}/", expect=404, by="python"),
]

P, Q, S = TABLES
NOBODY = "00000000-0000-4000-8000-000000000000"
ONE_POLICY = "/api/v1/fx/policies/{shared}/"
NEW_SET = {"base_currency": "usd", "rate_date": "2026-03-04", "rates": {"eur": "0.91", "GBP": 0.78125, "USD": 1}}
#: The base, date and source of the first set.
AGAIN = {"rate_date": "2026-01-01", "source": "ecb", "rates": {"NOK": "11.5"}, "note": "Neu"}
NEW_POLICY = {"reporting_currency": "nok", "rate_mode": "pinned", "pinned_rate_set_id": "{fx_set0}", "note": "ü"}
OLD_QUOTES = 3 + len(RATES)


def write(method: str, name: str, path: str, body: object = None, expect: int = 200, **how) -> Case:
    how = {"who": "manager", "leaves": {}} | how
    return Case(name, path, method=method, body=body, expect=expect, **how)


def refused(method: str, name: str, path: str, body: object, expect: int, **how) -> Case:
    return write(method, name, path, body, expect, **({"by": "python"} | how))


CASES += [
    write("POST", "new set", SETS, NEW_SET, 201, leaves={f"INSERT {S}": 1, f"INSERT {Q}": 2}),
    write(
        "POST",
        "new locked set",
        SETS,
        NEW_SET | {"lock": True, "source": "", "source_ref": "§ 4"},
        201,
        leaves={f"INSERT {S}": 1, f"INSERT {Q}": 2},
    ),
    write(
        "POST",
        "a set recorded again",
        SETS,
        AGAIN,
        201,
        leaves={f"UPDATE {S}": 1, f"DELETE {Q}": OLD_QUOTES, f"INSERT {Q}": 1},
    ),
    write(
        "POST",
        "new set twice",
        SETS,
        NEW_SET,
        201,
        again=201,
        leaves={f"INSERT {S}": 1, f"INSERT {Q}": 4, f"DELETE {Q}": 2},
    ),
    refused("POST", "record a locked set", SETS, AGAIN | {"rate_date": "2026-01-02", "source": "manual"}, 409),
    refused("POST", "a rate of nothing", SETS, NEW_SET | {"rates": {"EUR": 0}}, 422),
    refused("POST", "a code that is none", SETS, NEW_SET | {"rates": {"E1R": 1}}, 422),
    refused("POST", "no rates", SETS, NEW_SET | {"rates": {}}, 422),
    refused("POST", "new set as editor", SETS, NEW_SET, 403, who="ann"),
    write("POST", "lock a set", SETS + "{fx_set0}/lock/", {"locked": True}, leaves={f"UPDATE {S}": 1}),
    write("POST", "unlock a set", SETS + "{fx_set1}/lock/", {"locked": False}, leaves={f"UPDATE {S}": 1}),
    write("POST", "lock a locked set", SETS + "{fx_set1}/lock/", {"locked": True}),
    write(
        "POST", "lock a set at once", SETS + "{fx_set0}/lock/", {"locked": True}, together=3, leaves={f"UPDATE {S}": 1}
    ),
    refused("POST", "lock no set", SETS + NOBODY + "/lock/", {"locked": True}, 404),
    refused("POST", "lock as editor", SETS + "{fx_set0}/lock/", {"locked": True}, 403, who="ann"),
    write(
        "DELETE",
        "delete a set",
        SETS + "{fx_set2}/",
        expect=204,
        again=404,
        leaves={f"DELETE {S}": 1, f"DELETE {Q}": 1},
    ),
    refused("DELETE", "delete a locked set", SETS + "{fx_set1}/", None, 409),
    refused("DELETE", "delete no set", SETS + NOBODY + "/", None, 404),
    refused("DELETE", "delete a set as editor", SETS + "{fx_set2}/", None, 403, who="ann"),
    write("PUT", "change a policy", ONE_POLICY, NEW_POLICY, leaves={f"UPDATE {P}": 1}),
    write(
        "PUT",
        "the policy as it is",
        ONE_POLICY,
        {
            "procurement_currency": "USD",
            "reporting_currency": "CHF",
            "rate_mode": "pinned",
            "pinned_rate_set_id": "{rate_set}",
            "max_rate_age_days": 45,
            "note": "Vertrag §7",
        },
    ),
    write(
        "PUT",
        "a first policy",
        "/api/v1/fx/policies/{own}/",
        {},
        who="lead",
        leaves={f"INSERT {P}": 1},
        before=no_policy,
    ),
    write("PUT", "a policy at once", ONE_POLICY, {"note": "x"}, together=3, leaves={f"UPDATE {P}": 1}),
    refused("PUT", "pinned to nothing", ONE_POLICY, {"rate_mode": "pinned"}, 404),
    refused("PUT", "pinned to no set", ONE_POLICY, {"rate_mode": "pinned", "pinned_rate_set_id": NOBODY}, 404),
    refused("PUT", "no such mode", ONE_POLICY, {"rate_mode": "spot"}, 422),
    refused("PUT", "a policy as editor", ONE_POLICY, {}, 403, who="ann"),
    refused("PUT", "a policy from outside", ONE_POLICY, {}, 404, who="stranger", by="rust"),
    write("DELETE", "delete a policy", ONE_POLICY, expect=204, again=404, leaves={f"DELETE {P}": 1}),
    refused(
        "DELETE", "delete a policy that is not", "/api/v1/fx/policies/{own}/", None, 404, who="lead", before=no_policy
    ),
    refused("DELETE", "delete a policy as editor", ONE_POLICY, None, 403, who="ann"),
    refused("DELETE", "delete a policy from outside", ONE_POLICY, None, 404, who="stranger", by="rust"),
]


RATE_MAP = "/api/v1/fx/rates/"
REVALUE = "/api/v1/fx/revalue/"
LINES = [
    {"currency": "usd", "baseline_amount": "1000", "current_amount": 1250.5, "ref": "PK-1", "description": "Stahl Ü"},
    {"currency": "EUR", "baseline_amount": 10, "current_amount": 10},
    {"currency": "ZZZ", "baseline_amount": "1.50", "current_amount": "2"},
    {"currency": "IRR", "baseline_amount": "100000", "current_amount": "90000"},
]
THEN_NOW = {"baseline_date": "2026-01-01", "current_date": "2026-01-02"}


def revalued(name: str, expect: int = 200, **more: object) -> Case:
    body = {"reporting_currency": "eur", "lines": LINES, **THEN_NOW}
    by = more.pop("by", "rust")
    return Case(name, REVALUE, method="POST", body={**body, **more}, expect=expect, by=by, leaves={})


CASES += [
    Case("the rates of the newest set", RATE_MAP),
    Case("the rates of a day", RATE_MAP + "?on_date=2026-01-01"),
    Case("the rates of one set on another base", RATE_MAP + "?rate_set_id={rate_set}&base=usd"),
    Case("the rates of a set that does not cover the day", RATE_MAP + "?rate_set_id={fx_set1}&on_date=2025-12-31"),
    Case("the shipped rates", RATE_MAP + "?on_date=2025-01-01", check=lambda body: body["origin"] == "seed"),
    Case("the shipped rates in yen", RATE_MAP + "?on_date=2025-01-01&base=JPY"),
    Case("rates of an unknown base", RATE_MAP + "?base=ZZZ", expect=422, by="python"),
    Case("rates of an unknown set", RATE_MAP + "?rate_set_id={nothing}", expect=404, by="python"),
    revalued("lines revalued"),
    revalued("lines revalued in yen", reporting_currency="JPY", baseline_date="2025-01-01"),
    revalued("by named sets", baseline_rate_set_id="{fx_set0}", current_rate_set_id="{fx_set1}"),
    revalued("under a pinned policy", project_id="{shared}"),
    revalued("nothing priced", lines=LINES[2:3]),
    revalued("an unknown reporting currency", reporting_currency="Q1Q", expect=422, by="python"),
    revalued("an unknown set to start from", baseline_rate_set_id=NOBODY, expect=404, by="python"),
    revalued("no lines", lines=[], expect=422, by="python"),
]

CHECKS = "/api/v1/fx/policies/{}/validation/"
_sets = seed


async def seed(world: World) -> None:  # noqa: F811
    """Also a later set of the second source, which its first one can be held against."""
    await _sets(world)
    later = await world.add(
        "oe_fx_rate_set",
        base_currency="EUR",
        source="manual",
        rate_date=date(2026, 2, 1),
        fetched_at=datetime(2026, 2, 1, 12, 30, tzinfo=UTC),
        note="",
        is_locked=False,
    )
    for currency, rate in (("USD", "1.5625"), ("GBP", "1.1625"), ("EUR", "1"), ("IRR", "0.0000000123")):
        await world.add("oe_fx_rate_quote", rate_set_id=later, currency=currency, rate=Decimal(rate))


def found(status: str, *rules: str):
    def check(body: dict) -> bool:
        told = {one["rule_id"] for one in body["errors"] + body["warnings"]}
        return body["status"] == status and told == {f"fx.{rule}" for rule in rules}

    return check


CASES += [
    Case(
        "rules of a pinned policy",
        CHECKS.format("{shared}"),
        check=found("errors", "quote_integrity", "policy_currency_coverage", "pinned_set_resolvable"),
    ),
    Case(
        "rules of live rates, today",
        CHECKS.format("{mine}"),
        check=found("errors", "quote_integrity", "quote_movement", "policy_currency_coverage", "rate_freshness"),
    ),
    Case(
        "rules of live rates, another day",
        CHECKS.format("{mine}") + "?on_date=2026-02-20",
        check=found("errors", "quote_integrity", "quote_movement", "policy_currency_coverage"),
    ),
    Case(
        "rules of the shipped rates",
        CHECKS.format("{own}") + "?on_date=2025-01-01",
        who="lead",
        check=lambda body: body["status"] == "passed",
    ),
    Case("rules without a policy", CHECKS.format("{own}"), who="lead", before=no_policy),
    Case("rules, a viewer", CHECKS.format("{shared}"), who="viewer"),
    Case("rules, a day that is none", CHECKS.format("{shared}") + "?on_date=x", expect=422, by="python"),
    Case("rules of a foreign project", CHECKS.format("{foreign}"), who="stranger", expect=404),
    Case("rules, a role that is none", CHECKS.format("{shared}"), who="nobody", expect=403),
]
