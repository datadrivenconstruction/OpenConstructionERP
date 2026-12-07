"""Sheet series, numbered versions and duplicate detection from file names and content hashes."""

from __future__ import annotations

import pytest

from app.modules.takeoff import revision_timeline as tl


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("A-101 Floor plan rev B.pdf", "A-101 Floor plan rev C.pdf"),
        ("A-101_Floor_plan_R2.pdf", "A-101_Floor_plan_R3.pdf"),
        ("A-101 Floor plan.pdf", "A-101 Floor plan (2).pdf"),
        ("A-101 Floor plan 2026-03-01.pdf", "A-101 Floor plan 14.04.2026.pdf"),
        ("A-101 Floor plan.pdf", "A-101 Floor plan - final.pdf"),
        ("A-101 Floor plan v1.PDF", "a-101 floor plan V12.pdf"),
        ("A-101 Floor plan rev C (2).pdf", "A-101 Floor plan.pdf"),
    ],
)
def test_same_series(a, b):
    assert tl.series_key(a) == tl.series_key(b) != ""


@pytest.mark.parametrize(
    ("a", "b"),
    [("A-101 Floor plan.pdf", "A-102 Floor plan.pdf"), ("Roof plan rev A.pdf", "Floor plan rev A.pdf")],
)
def test_different_series(a, b):
    assert tl.series_key(a) != tl.series_key(b)


def test_revision_token():
    assert tl.revision_token("A-101 rev C.pdf") == "C"
    assert tl.revision_token("A-101_R07.pdf") == "07"
    assert tl.revision_token("A-101.pdf") is None
    assert tl.revision_token("A-101 rev C (2).pdf") == "C"


def doc(i, name, day, sha=None, pages=1):
    return {"id": i, "filename": name, "created_at": f"2026-03-{day:02d}T10:00:00", "pages": pages, "sha256": sha}


def test_versions_are_numbered_in_issue_order_even_when_uploaded_out_of_order():
    docs = [doc("c", "S rev C.pdf", 1), doc("a", "S rev A.pdf", 3), doc("b", "S rev B.pdf", 2)]
    (s,) = tl.build_timeline(docs)
    assert [(v["id"], v["version"], v["previous_id"]) for v in s["versions"]] == [
        ("a", 1, None),
        ("b", 2, "a"),
        ("c", 3, "b"),
    ]
    assert s["latest_id"] == "c" and s["version_count"] == 3


def test_upload_time_orders_when_names_carry_no_revision():
    docs = [doc("n", "Plan.pdf", 5), doc("o", "Plan (2).pdf", 9)]
    (s,) = tl.build_timeline(docs)
    assert [v["id"] for v in s["versions"]] == ["n", "o"]


def test_identical_content_is_a_duplicate_with_no_version_of_its_own():
    docs = [doc("a", "S rev A.pdf", 1, "h1"), doc("b", "S rev B.pdf", 2, "h2"), doc("b2", "S rev B (2).pdf", 3, "h2")]
    (s,) = tl.build_timeline(docs)
    dup = next(v for v in s["versions"] if v["id"] == "b2")
    assert dup["duplicate_of"] == "b" and dup["version"] is None
    assert s["version_count"] == 2 and s["latest_id"] == "b"


def test_duplicate_across_unrelated_names_is_not_merged_into_a_series():
    docs = [doc("a", "Alpha.pdf", 1, "h"), doc("b", "Beta.pdf", 2, "h")]
    assert len(tl.build_timeline(docs)) == 2


def test_predecessor_for_new_upload():
    docs = [doc("a", "S rev A.pdf", 1, "h1"), doc("b", "S rev B.pdf", 2, "h2")]
    assert tl.predecessor_for("S rev C.pdf", "h3", docs)["previous_id"] == "b"
    assert tl.predecessor_for("S rev C.pdf", "h3", docs)["version"] == 3
    assert tl.predecessor_for("S rev B.pdf", "h2", docs)["duplicate_of"] == "b"
    assert tl.predecessor_for("Other.pdf", "h9", docs)["previous_id"] is None


def test_empty_and_odd_names():
    assert tl.build_timeline([]) == []
    out = tl.build_timeline([doc("x", "", 1), doc("y", ".pdf", 2)])
    assert len(out) == 2  # nameless files never collapse into one series
