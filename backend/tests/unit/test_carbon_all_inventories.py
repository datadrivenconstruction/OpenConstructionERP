"""Project carbon totals read every inventory."""

import inspect

from app.modules.carbon.service import CarbonService


def test_totals_and_progress_are_not_cut_at_one_page() -> None:
    for method in (CarbonService.project_dashboard, CarbonService.target_progress):
        assert "limit=None" in inspect.getsource(method)
