"""A surface named in any script can be downloaded."""

from app.modules.survey_core.router import download


def test_a_name_outside_latin_1_is_carried_in_the_header() -> None:
    response = download("a,b", "csv", "\u5730\u5f62", [])

    assert "filename*=UTF-8''%E5%9C%B0%E5%BD%A2" in response.headers["content-disposition"]
