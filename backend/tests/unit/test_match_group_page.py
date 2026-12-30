"""The group list refuses a page that starts before the first row."""

import inspect
from typing import get_args, get_type_hints

from annotated_types import Ge

from app.modules.match_elements.router import list_groups
from app.modules.match_elements.service import MatchElementsService


def test_page_bounds_cannot_be_negative() -> None:
    hints = get_type_hints(list_groups, include_extras=True)

    for name in ("limit", "offset"):
        query = get_args(hints[name])[1]
        assert Ge(ge=0) in query.metadata


def test_groups_of_one_size_break_ties_by_id() -> None:
    source = inspect.getsource(MatchElementsService.list_groups)

    assert "MatchGroup.element_count.desc(), MatchGroup.id" in source
