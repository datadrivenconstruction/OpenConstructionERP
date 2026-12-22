"""us-texas ships a demo located in Texas, not the generic US one; California keeps its own."""

from __future__ import annotations

from app.core.demo_projects import DEMO_TEMPLATES, PACK_DEMO_PROJECT


def test_state_demos_sit_in_their_own_state() -> None:
    for demo_id, code in (("office-houston", "US-TX"), (PACK_DEMO_PROJECT["us-california"], "US-CA")):
        template = DEMO_TEMPLATES[demo_id]
        assert template.subdivision_code == code
        assert template.currency == "USD"


def test_texas_demo_is_complete_and_imperial() -> None:
    t = DEMO_TEMPLATES["office-houston"]
    positions = [p for s in t.sections for p in s[3]]
    assert len(positions) >= 55 and t.schedule_activities and t.tender_packages and t.planned_budget > 0
    assert {"sf", "cy", "lf"} <= {p[2] for p in positions}
