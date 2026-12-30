"""Cases for the Mexico pack: fixed reference data and the IVA breakdown."""

from __future__ import annotations

from kit import Case, World

API = "/api/v1/mexico-pack"
IVA = f"{API}/iva/calculate/"

TABLES: list[str] = []


async def seed(world: World) -> None:
    """Nothing is stored: every answer comes from the pack or from the query."""


EMPTY: list[Case] = []

#: Amounts with halves, more places than cents, none at all, and very large ones.
AMOUNTS = ["0", "1", "100.00", "0.125", "0.135", "1234.565", "3.125", "99999999999999.99", ".5", "7."]

CASES = [
    *[
        Case(part, f"{API}/{part}/")
        for part in ("config", "states", "apu/structure", "tax/iva", "cfdi", "social-housing", "safety")
    ],
    *[
        Case(f"{kind} on {amount}", f"{IVA}?amount={amount}&kind={kind}")
        for kind in ("standard", "border", "zero")
        for amount in AMOUNTS
    ],
    Case("standard by default", f"{IVA}?amount=250.10"),
    Case("an unknown kind", f"{IVA}?amount=1&kind=reduced", expect=422, by="python"),
    Case("a negative amount", f"{IVA}?amount=-1", expect=422, by="python"),
    Case("no number", f"{IVA}?amount=abc", expect=422, by="python"),
    Case("no amount", IVA, expect=422, by="python"),
]

BASE = {IVA: f"{IVA}?amount=1500.75"}
