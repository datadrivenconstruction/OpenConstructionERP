"""A goods receipt line cannot reject more units than arrived on it.

Rejected is a part of received: "received 5, rejected 8" is a typing error, not
a delivery, and was stored as it came, so the line read as a negative acceptance.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.modules.procurement.schemas import GRItemCreate


def test_rejecting_more_than_received_is_refused() -> None:
    with pytest.raises(ValidationError, match="rejected"):
        GRItemCreate(quantity_received="5", quantity_rejected="8")


@pytest.mark.parametrize(("received", "rejected"), [("5", "0"), ("5", "5"), ("5.5", "0.5"), ("0", "0")])
def test_rejecting_up_to_the_received_quantity_is_accepted(received: str, rejected: str) -> None:
    line = GRItemCreate(quantity_received=received, quantity_rejected=rejected)
    assert line.quantity_rejected == rejected
