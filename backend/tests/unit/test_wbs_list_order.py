"""Nodes with one sort number keep their order."""

import inspect

from app.modules.projects.router import list_wbs_nodes


def test_wbs_list_ends_with_a_unique_key() -> None:
    assert "ProjectWBS.sort_order, ProjectWBS.id" in inspect.getsource(list_wbs_nodes)
