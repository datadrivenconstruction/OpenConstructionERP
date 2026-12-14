# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""Every booking rationale line carries a translation key and its parameters beside the English text."""

from __future__ import annotations

from types import SimpleNamespace

from app.modules.finance.invoice_capture_logic import propose_booking


def _acc(code: str, name: str, kind: str):
    return SimpleNamespace(code=code, name=name, account_type=kind, is_active=True)


def test_an_empty_chart_gives_a_key_not_only_english() -> None:
    proposal = propose_booking(accounts=[])
    assert proposal.rationale_keys == [{"key": "finance.inbox.why_no_chart", "params": {}}]
    assert len(proposal.rationale) == len(proposal.rationale_keys)
    assert proposal.to_dict()["rationale_keys"] == proposal.rationale_keys


def test_account_lines_carry_the_account_as_a_parameter() -> None:
    accounts = [
        _acc("5000", "Cost of construction", "expense"),
        _acc("2000", "Accounts Payable", "liability"),
        _acc("1400", "Input tax recoverable", "asset"),
    ]
    proposal = propose_booking(accounts=accounts, has_tax=True)
    keys = {k["key"]: k["params"] for k in proposal.rationale_keys}
    assert keys["finance.inbox.why_default_expense"] == {"account": "5000 Cost of construction"}
    assert keys["finance.inbox.why_credit"] == {"account": "2000 Accounts Payable"}
    assert len(proposal.rationale) == len(proposal.rationale_keys)


def test_keyword_matches_use_their_own_keys() -> None:
    accounts = [_acc("5030", "Subcontractor costs", "expense"), _acc("2000", "Accounts Payable", "liability")]
    proposal = propose_booking(accounts=accounts, supplier_name="ACME subcontract Ltd")
    assert proposal.rationale_keys[0]["key"] == "finance.inbox.why_subcontractor"
