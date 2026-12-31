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

APU = f"{API}/apu/integrate/"
HELD = f"{API}/retenciones/calculate/"
BUILD = "materiales=1000.005&mano_de_obra=250.125&indirectos_pct=12.5&utilidad_pct=10"


def post(name: str, path: str, expect: int = 200, **how: object) -> Case:
    return Case(name, path, method="POST", expect=expect, **how)


BASE["POST " + APU] = f"{APU}?{BUILD}"
BASE["POST " + HELD] = f"{HELD}?subtotal=1234.565"
CASES += [
    post("a unit price", f"{APU}?{BUILD}", again=200),
    post(
        "a unit price with every part", f"{APU}?{BUILD}&maquinaria=7.&financiamiento_pct=2.5&cargos_adicionales_pct=0"
    ),
    post("a unit price at once", f"{APU}?{BUILD}", together=4, statuses=(200,)),
    post("a percentage above 100", f"{APU}?{BUILD}&financiamiento_pct=101", 422, by="python"),
    post("no materials", f"{APU}?mano_de_obra=1&indirectos_pct=1&utilidad_pct=1", 422, by="python"),
    post("a unit price, no sign-in", f"{APU}?{BUILD}", 401, who=None),
    post("withholdings", f"{HELD}?subtotal=1234.565"),
    post("withholdings, both", f"{HELD}?subtotal=100000&retener_isr=true&isr_retention_pct=10&iva_retention_pct=4"),
    post("nothing withheld", f"{HELD}?subtotal=99.99&retener_iva=false&iva_retention_pct=500"),
    post("a withholding above 100", f"{HELD}?subtotal=1&iva_retention_pct=101", 422, by="python"),
    post("a negative subtotal", f"{HELD}?subtotal=-1", 422, by="python"),
    post("withholdings, no sign-in", f"{HELD}?subtotal=1", 401, who=None),
]
