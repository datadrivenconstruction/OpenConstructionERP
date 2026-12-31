"""Cases for the configuration of the us_pr_pack pack."""

from __future__ import annotations

from kit import Case, World

API = "/api/v1/us-pr-pack"

TABLES: list[str] = []


async def seed(world: World) -> None:
    """The answer comes from no table."""


EMPTY: list[Case] = []

CASES = [
    Case("configuration", f"{API}/config/"),
    Case("municipalities", f"{API}/municipalities/"),
    Case("without a sign-in", f"{API}/config/", who=None, expect=401),
]

VALIDATE = f"{API}/rates/validate/"
ROW = {
    "category": "labor",
    "description": " Mason ",
    "unit": "h",
    "rate": "25.50",
    "effective_date": "2026-05-01",
    "source": "Quote",
    "geography": "PR",
}


def rows(name: str, *sent: dict, **how) -> Case:  # noqa: ANN003
    return Case(f"rates, {name}", VALIDATE, method="POST", body={"rows": list(sent)}, **how)


CASES += [
    rows("a good one", ROW),
    rows("whole and verified", {**ROW, "rate": 3, "verified": "no", "currency": "eur"}),
    rows("none"),
    rows("an empty row", {}),
    rows("a free one", {**ROW, "rate": "0.00"}, {**ROW, "category": "other", "rate": -1}),
    rows("a day in another form", {**ROW, "effective_date": "20260501"}, by="python"),
    rows("a rate that is a fraction", {**ROW, "rate": 2.5}, by="python"),
    rows("without a sign-in", ROW, who=None, expect=401),
]
