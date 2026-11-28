"""Insurance status: an unverified bidder upload is shown as awaiting review, never as compliant."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from types import SimpleNamespace

from app.modules.subcontractors.insurance import certificate_payload, overall_status

TODAY = date(2026, 6, 1)


def _cert(*, source: str | None = None, verified: bool = False, days: int = 300):
    meta: dict = {}
    if source:
        meta["source"] = source
    if verified:
        meta["review"] = {"verified_at": "2026-05-01T00:00:00Z"}
    return SimpleNamespace(
        id=uuid.uuid4(),
        subcontractor_id=uuid.uuid4(),
        cert_type="insurance",
        is_mandatory=True,
        valid_until=TODAY + timedelta(days=days),
        issue_date=None,
        revoked=False,
        issued_by=None,
        metadata_=meta,
    )


def _status(*certs) -> str:
    return overall_status([certificate_payload(c, TODAY) for c in certs], blocked=False)


def test_unverified_bidder_cert_alone_is_awaiting_review() -> None:
    assert _status(_cert(source="bid_portal")) == "awaiting_review"


def test_verified_bidder_cert_is_compliant() -> None:
    assert _status(_cert(source="bid_portal", verified=True)) == "compliant"


def test_staff_upload_is_compliant() -> None:
    assert _status(_cert()) == "compliant"


def test_unverified_cert_next_to_expiring_staff_cert_is_expiring() -> None:
    assert _status(_cert(source="bid_portal"), _cert(days=10)) == "expiring"


def test_unverified_cert_never_makes_firm_expiring() -> None:
    assert _status(_cert(source="bid_portal", days=5)) == "awaiting_review"


def test_blocked_wins() -> None:
    payloads = [certificate_payload(_cert(source="bid_portal"), TODAY)]
    assert overall_status(payloads, blocked=True) == "non_compliant"
