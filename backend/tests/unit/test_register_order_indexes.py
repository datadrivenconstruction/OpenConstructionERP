"""The registers listed newest first have an index in that order."""

import pytest

from app.modules.correspondence.models import Correspondence
from app.modules.ncr.models import NCR
from app.modules.tasks.models import Task


@pytest.mark.parametrize("model", [NCR, Task, Correspondence])
def test_register_has_an_index_in_list_order(model: type) -> None:
    columns = [[column.name for column in index.columns] for index in model.__table__.indexes]

    assert ["project_id", "created_at", "id"] in columns
