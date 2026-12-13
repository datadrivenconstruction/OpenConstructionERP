"""PUT /federations/{id}: explicit nulls on NOT NULL columns are rejected (422), not a 500."""

import pytest
from pydantic import ValidationError

from app.modules.bim_hub.schemas import FederationUpdate


@pytest.mark.parametrize("field", ["name", "shared_units", "origin_offset"])
def test_explicit_null_rejected(field: str) -> None:
    with pytest.raises(ValidationError):
        FederationUpdate(**{field: None})


def test_omitted_fields_stay_unset() -> None:
    payload = FederationUpdate(description=None)
    assert payload.model_dump(exclude_unset=True) == {"description": None}
