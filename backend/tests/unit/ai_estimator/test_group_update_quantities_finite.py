"""A stage-2 quantity edit must be a finite number."""

import pytest
from pydantic import ValidationError

from app.modules.ai_estimator.schemas import GroupUpdate


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_quantity_is_rejected(bad: float) -> None:
    with pytest.raises(ValidationError):
        GroupUpdate(quantities={"area": bad})


def test_finite_quantity_is_accepted() -> None:
    assert GroupUpdate(quantities={"area": 12.5}).quantities == {"area": 12.5}
