# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document agent: paragraph/cell locators, clause extraction, risk flags and citation enforcement.

Pure tests over extracted text shaped like the file-search extractor's output (lines joined by
newlines, pages by form feeds, no blank lines between paragraphs).
"""

from __future__ import annotations

import json
import uuid

import pytest

from app.modules.doc_assistant.citations import UnitIndex, check, enforce
from app.modules.doc_assistant.clauses import extract_clauses, not_found, risk_flags
from app.modules.doc_assistant.document_agent import DocumentAgent, _extractive
from app.modules.doc_assistant.units import as_passages, document_units, record_units

CONTRACT = "\f".join(
    [
        # page 1
        "CONDITIONS OF CONTRACT\n"
        "1. Definitions\n"
        "In this Contract the Employer means the party named in the Appendix and the Contractor means the\n"
        "party whose tender has been accepted.\n"
        "14.3 Payment\n"
        "The Employer shall pay each certified amount within 75 days after receipt of the Contractor's\n"
        "invoice.\n"
        "14.4 The Contractor shall not be paid until receipt of payment from the Employer by the Main\n"
        "Contractor for the same work.\n",
        # page 2
        "14.9 Retention\n"
        "The Employer may retain 10 % of each interim payment as retention money until the total\n"
        "reaches the limit in the Appendix.\n"
        "8.7 Delay Damages\n"
        "If the Contractor fails to complete the Works by the Time for Completion, the Contractor shall pay\n"
        "liquidated damages of 1 % of the Contract Price per day of delay.\n"
        "Schedule of rates\n"
        "Item\tDescription\tRate\n"
        "A1\tExcavation in rock\tEUR 45.00\n"
        "A2\tReinforced concrete C30/37\tEUR 210.00\n",
        # page 3
        "20.1 Claims\n"
        "The Contractor shall give notice within 14 days after becoming aware of the event, otherwise the\n"
        "Contractor shall not be entitled to any extension of time and the Employer is discharged.\n"
        "13.1 Variations may be initiated by the Engineer by an instruction in writing at any time before the\n"
        "Taking-Over Certificate is issued.\n",
    ]
)
SOURCE = {"source_kind": "document", "source_id": "doc-1"}


def _units():
    return document_units(CONTRACT)


def test_paragraphs_are_numbered_per_page_and_carry_clause_numbers() -> None:
    units = [u for u in _units() if u.kind == "paragraph"]
    page1 = [u for u in units if u.page == 1]
    assert [u.paragraph for u in page1] == list(range(1, len(page1) + 1))
    pay = next(u for u in page1 if "75 days" in u.text)
    # a clause heading stays with its body, so the body is cited with its clause number
    assert pay.text.startswith("14.3 Payment The Employer shall pay") and pay.text.endswith("invoice.")
    assert pay.clause == "14.3"
    assert next(u for u in page1 if u.text.startswith("14.4")).clause == "14.4"
    assert next(u for u in units if u.page == 3 and u.text.startswith("13.1")).clause == "13.1"


def test_table_rows_become_addressable_cells_with_column_names() -> None:
    cells = [u for u in _units() if u.kind == "cell"]
    rate = next(c for c in cells if c.text == "EUR 210.00")
    assert (rate.page, rate.table, rate.row, rate.col, rate.column) == (2, 1, 3, 3, "Rate")
    assert rate.label == "p. 2, table 1, row 3, col 3 (Rate)"
    # the paragraph after the table is still numbered on its own
    assert all(u.page != 2 or u.kind == "cell" or "\t" not in u.text for u in _units())


def test_clauses_are_extracted_with_values() -> None:
    found: dict = {}
    for f in extract_clauses(_units()):
        found.setdefault(f["category"], f)
    assert found["payment_terms"]["values"]["days"] == 75
    assert found["retention"]["values"]["percent"] == 10.0
    ld = found["liquidated_damages"]["values"]
    assert ld["rate_percent"] == 1.0 and ld["per"] == "day" and ld["cap_percent"] is None
    assert found["notice_time_bar"]["values"]["days"] == 14
    assert found["change_procedure"]["values"]["in_writing"] is True
    assert not_found(list(found.values())) == ["termination_convenience"]
    pwp = [f for f in extract_clauses(_units()) if f["values"].get("pay_when_paid")]
    assert pwp and pwp[0]["citations"][0]["paragraph"] is not None


def test_risk_flags_cite_the_sentence_they_come_from() -> None:
    units = _units()
    flags = risk_flags(extract_clauses(units))
    codes = {f["code"] for f in flags}
    assert {
        "pay_when_paid",
        "payment_slow",
        "retention_above_usual",
        "ld_uncapped",
        "ld_rate_high",
        "time_bar_short",
    } <= codes
    assert flags[0]["severity"] == "high"
    kept, dropped = enforce(flags, UnitIndex(units), source=SOURCE)
    assert dropped == [] and len(kept) == len(flags)
    ld = next(f for f in kept if f["code"] == "ld_uncapped")
    assert ld["citations"][0]["page"] == 2 and "liquidated damages of 1 %" in ld["citations"][0]["quote"]


@pytest.mark.parametrize(
    ("citation", "reason"),
    [
        ({"quote": "within 75 days"}, "no_locator"),
        ({"page": 1, "quote": "within 75 days"}, "no_locator"),
        ({"page": 1, "paragraph": 99, "quote": "within 75 days"}, "no_such_unit"),
        ({"page": 9, "paragraph": 1, "quote": "x"}, "no_such_unit"),
        ({"page": 1, "paragraph": 4, "quote": ""}, "no_quote"),
        ({"page": 1, "paragraph": 4, "quote": "within 30 days of the invoice"}, "quote_not_in_unit"),
    ],
)
def test_bad_citations_are_refused(citation, reason) -> None:
    index = UnitIndex(_units())
    assert check(citation, index).reason == reason


def test_good_citations_pass_with_whitespace_and_typography_differences() -> None:
    units = _units()
    pay = next(u for u in units if "75 days" in u.text)
    index = UnitIndex(units)
    assert check(
        {"page": pay.page, "paragraph": pay.paragraph, "quote": "pay each   certified amount within 75 days"}, index
    ).ok
    assert check({"page": 2, "table": 1, "row": 3, "col": 3, "quote": "EUR 210.00"}, index).ok


def test_enforce_drops_uncited_and_half_cited_statements() -> None:
    units = _units()
    pay = next(u for u in units if "75 days" in u.text)
    good = {"page": pay.page, "paragraph": pay.paragraph, "quote": "within 75 days"}
    kept, dropped = enforce(
        [
            {"text": "Payment within 75 days.", "citations": [good]},
            {"text": "Payment within 30 days.", "citations": []},
            {"text": "Half supported.", "citations": [good, {"page": 1, "paragraph": 99, "quote": "x"}]},
        ],
        UnitIndex(units),
        source=SOURCE,
    )
    assert [k["text"] for k in kept] == ["Payment within 75 days."]
    assert (
        kept[0]["citations"][0]["label"] == f"p. 1, ¶ {pay.paragraph}, cl. 14.3" or kept[0]["citations"][0]["page"] == 1
    )
    assert [d["reason"] for d in dropped] == ["no_citation", "no_such_unit"]


def test_extractive_answer_quotes_the_paragraph() -> None:
    from app.modules.doc_assistant.core import BM25Index

    units = _units()
    hits = BM25Index(as_passages(units, source_kind="document", source_id="d", title="C", link="/d")).search(
        "how much retention is held", k=6
    )
    claims = _extractive("how much retention is held", hits)
    kept, _ = enforce(claims, UnitIndex(units), source=SOURCE)
    assert kept and "10 %" in kept[0]["text"] and kept[0]["citations"][0]["page"] == 2


def test_rfi_units_are_addressed_by_field_and_paragraph() -> None:
    units = record_units(
        [("question", "Which concrete class applies to the slab?"), ("response", "Use C30/37 as per spec 03 30 00.")]
    )
    assert [u.label for u in units] == ["question, ¶ 1", "response, ¶ 1"]
    index = UnitIndex(units)
    assert check({"field": "response", "paragraph": 1, "quote": "Use C30/37"}, index).ok
    assert check({"field": "question", "paragraph": 1, "quote": "Use C30/37"}, index).reason == "quote_not_in_unit"


class _StubAgent(DocumentAgent):
    def __init__(self, units, llm=None) -> None:
        super().__init__(session=None, llm=llm)
        self._units = units

    async def load(self, *args, **kwargs):
        return {
            "source_kind": "document",
            "source_id": "d",
            "title": "Contract",
            "link": "/d",
            "revision": None,
        }, self._units


@pytest.mark.asyncio
async def test_model_claims_with_fake_quotes_are_dropped_and_the_answer_falls_back_or_refuses() -> None:
    async def lying_llm(system, prompt):
        claim = {"text": "Retention is 3 %.", "unit": 1, "quote": "retain 3 % of each payment"}
        return json.dumps({"claims": [claim]}), 10

    agent = _StubAgent(_units(), llm=lying_llm)
    pid, uid, sid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    res = await agent.ask(pid, uid, "editor", "document", sid, "What retention percentage is held?")
    assert res["status"] == "answered" and res["mode"] == "extractive"
    assert all("3 %" not in c["text"] for c in res["claims"])
    assert res["dropped"][0]["reason"] == "quote_not_in_unit"

    off_topic = await agent.ask(pid, uid, "editor", "document", sid, "What colour is the site office roof?")
    assert off_topic["status"] == "refused" and off_topic["claims"] == []


@pytest.mark.asyncio
async def test_model_claims_with_verbatim_quotes_are_kept_with_locators() -> None:
    async def honest_llm(system, prompt):
        n = next(line for line in prompt.splitlines() if "retention money" in line).split("]")[0].strip("[")
        claim = {"text": "Ten percent is retained.", "unit": int(n), "quote": "retain 10 % of each interim payment"}
        return json.dumps({"claims": [claim]}), 10

    agent = _StubAgent(_units(), llm=honest_llm)
    res = await agent.ask(
        uuid.uuid4(), uuid.uuid4(), "editor", "document", uuid.uuid4(), "What retention percentage is held?"
    )
    assert res["status"] == "answered" and res["mode"] == "generated"
    cit = res["claims"][0]["citations"][0]
    assert cit["page"] == 2 and cit["paragraph"] is not None and cit["source_id"] == "d"
