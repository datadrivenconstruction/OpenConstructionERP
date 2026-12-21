# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A BCF archive with values wider than our columns imports the rest and names the bad topic."""

from __future__ import annotations

from app.modules.bcf import bcf_xml
from app.modules.bcf.schemas import BCFImportReport
from app.modules.bcf.service import _fit_parsed_topic

GUID = "3f2504e0-4f89-11d3-9a0c-0305e82c3301"


def _report() -> BCFImportReport:
    return BCFImportReport(status="passed", detected_version="2.1", issues=[])


def test_over_long_text_is_clipped_with_a_warning():
    pt = bcf_xml.ParsedTopic(
        guid=GUID,
        title="T" * 700,
        topic_status="S" * 150,
        assigned_to="a" * 300,
        comments=[bcf_xml.ParsedComment(guid=GUID, author="b" * 400)],
    )
    report = _report()
    assert _fit_parsed_topic(pt, report) is True
    assert (len(pt.title), len(pt.topic_status), len(pt.assigned_to)) == (500, 100, 255)
    assert len(pt.comments[0].author) == 255
    assert [i.code for i in report.issues] == ["field_clipped"] * 4
    assert all(i.location == f"topic {GUID}" for i in report.issues)


def test_topic_with_unstorable_guid_is_skipped_and_named():
    pt = bcf_xml.ParsedTopic(guid="x" * 60, title="Duct through beam")
    report = _report()
    assert _fit_parsed_topic(pt, report) is False
    assert report.issues[0].code == "topic_guid_too_long"
    assert "Duct through beam" in report.issues[0].message


def test_comment_and_viewpoint_with_unstorable_guid_are_dropped():
    pt = bcf_xml.ParsedTopic(
        guid=GUID,
        title="ok",
        comments=[bcf_xml.ParsedComment(guid="c" * 50), bcf_xml.ParsedComment(guid=GUID, viewpoint_guid="v" * 50)],
        viewpoints=[bcf_xml.ParsedViewpoint(guid="v" * 50), bcf_xml.ParsedViewpoint(guid=GUID)],
    )
    report = _report()
    assert _fit_parsed_topic(pt, report) is True
    assert len(pt.comments) == 1 and pt.comments[0].viewpoint_guid is None
    assert len(pt.viewpoints) == 1
    assert {i.code for i in report.issues} == {"comment_guid_too_long", "viewpoint_guid_too_long"}


def test_a_topic_that_fits_is_untouched():
    pt = bcf_xml.ParsedTopic(guid=GUID, title="Pipe clash", topic_status="Open")
    report = _report()
    assert _fit_parsed_topic(pt, report) is True
    assert report.issues == []
