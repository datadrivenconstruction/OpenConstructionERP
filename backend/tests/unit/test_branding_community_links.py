"""The workspace switch that hides links to the public community page."""

from app.core.app_branding import DEFAULT_BRANDING, read_branding, sanitise, write_branding


def test_community_links_default_on() -> None:
    assert DEFAULT_BRANDING["show_community_links"] is True
    assert sanitise({})["show_community_links"] is True


def test_community_links_only_explicit_false_turns_off() -> None:
    assert sanitise({"show_community_links": False})["show_community_links"] is False
    assert sanitise({"show_community_links": None})["show_community_links"] is True


def test_community_links_round_trip(tmp_path) -> None:
    write_branding({"show_community_links": False}, data_dir=tmp_path)
    assert read_branding(data_dir=tmp_path)["show_community_links"] is False
