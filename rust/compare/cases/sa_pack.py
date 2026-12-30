"""South Africa pack: what the pack declares, and the value added tax of an amount."""

import shipped
from kit import Case
from shipped import TABLES, seed

__all__ = ["CASES", "EMPTY", "QUERY", "TABLES", "seed"]

VAT = "/api/v1/sa-pack/vat/calculate/"
QUERY = {VAT: "?amount=100"}

CASES = shipped.cases(
    "/api/v1/sa-pack/cidb/grades/",
    "/api/v1/sa-pack/config/",
    "/api/v1/sa-pack/provinces/",
    "/api/v1/sa-pack/procurement/pppfa/",
)
EMPTY = CASES[:1]
CASES += [
    Case(f"tax of {amount}", f"{VAT}?amount={amount}", check=lambda body: body["vat_rate"] == "0.15")
    for amount in ("0", "100", "0.10", "33.30", "33.10", "2.675", "2.665", "1234567890123.455", "%2B5", ".5", "5.")
]
CASES += [
    Case("tax at zero", VAT + "?amount=12.345&kind=zero", check=lambda body: body["vat"] == "0.00"),
    Case("tax of a negative amount", VAT + "?amount=-1", expect=422),
    Case("tax of a negative amount of an unknown kind", VAT + "?amount=-0.001&kind=x", expect=422),
    Case("tax of minus zero", VAT + "?amount=-0", by="python"),
    Case("tax with an exponent", VAT + "?amount=1e3", by="python"),
    Case("tax of an unknown kind", VAT + "?amount=1&kind=reduced", expect=422, by="python"),
    Case("tax of no kind", VAT + "?amount=1&kind=", expect=422, by="python"),
    Case("tax of no number", VAT + "?amount=ten", expect=422, by="python"),
    Case("tax of NaN", VAT + "?amount=NaN", expect=0, by="python"),
    Case("tax without an amount", VAT, expect=422, by="python"),
    Case("tax, no sign-in", VAT + "?amount=1", who=None, expect=401),
]
