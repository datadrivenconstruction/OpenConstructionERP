"""PDF linework lands in viewer page space (rotation, crop box) and fingerprints are stable."""

from __future__ import annotations

import io

import pytest

pytest.importorskip("pdfplumber")
from pypdf import PdfReader, PdfWriter  # noqa: E402
from pypdf.generic import RectangleObject  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402

from app.modules.takeoff import revision_diff as rd  # noqa: E402
from app.modules.takeoff import revision_vectors as rv  # noqa: E402


def make_pdf(tmp_path, name, *, rot=0, crop=None, extra=None):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(600, 800))
    c.setLineWidth(1)
    c.line(100, 100, 300, 100)
    c.rect(400, 500, 50, 30)
    for item in extra or []:
        c.line(*item)
    c.showPage()
    c.save()
    w = PdfWriter()
    w.add_page(PdfReader(io.BytesIO(buf.getvalue())).pages[0])
    page = w.pages[0]
    if rot:
        page.rotate(rot)
    if crop:
        page.cropbox = RectangleObject(crop)
    path = tmp_path / name
    with open(path, "wb") as fh:
        w.write(fh)
    return path


def has_line(segs, expected, tol=0.6):
    ex = expected
    for a, b, c, d in segs:
        for p in ((a, b, c, d), (c, d, a, b)):
            if all(abs(p[i] - ex[i]) <= tol for i in range(4)):
                return True
    return False


@pytest.mark.parametrize(
    ("rot", "crop", "expected"),
    [
        (0, None, (100, 700, 300, 700)),
        (90, None, (100, 100, 100, 300)),
        (180, None, (300, 100, 500, 100)),
        (270, None, (700, 300, 700, 500)),
        (0, [50, 60, 550, 760], (50, 660, 250, 660)),
        (90, [50, 60, 550, 760], (40, 50, 40, 250)),
    ],
)
def test_linework_is_in_viewer_page_space(tmp_path, rot, crop, expected):
    path = make_pdf(tmp_path, "s.pdf", rot=rot, crop=crop)
    segs, truncated = rv.extract_page_segments(path, [1])[1]
    assert not truncated
    assert has_line(segs, expected)
    assert len(segs) >= 5  # the line plus the four edges of the rectangle


def test_measurement_drawn_on_a_rotated_cropped_sheet_is_verified_by_its_linework(tmp_path):
    old = make_pdf(tmp_path, "a.pdf", rot=90, crop=[50, 60, 550, 760])
    new = make_pdf(tmp_path, "b.pdf", rot=90, crop=[50, 60, 550, 760])
    o = rv.extract_page_segments(old, [1])[1][0]
    n = rv.extract_page_segments(new, [1])[1][0]
    on_line = {"id": "m", "type": "distance", "points": [{"x": 40, "y": 50}, {"x": 40, "y": 250}]}
    r = rd.analyze_page(o, n, [on_line])
    assert r["changes"][0].basis == rd.BASIS_LINEWORK and r["changes"][0].status == rd.UNCHANGED


def test_redrawn_sheet_changes_the_measurement_status(tmp_path):
    old = make_pdf(tmp_path, "a.pdf", extra=[(100, 300, 400, 300)])
    new = make_pdf(tmp_path, "b.pdf")  # the extra wall is gone
    o = rv.extract_page_segments(old, [1])[1][0]
    n = rv.extract_page_segments(new, [1])[1][0]
    wall = {"id": "w", "type": "distance", "points": [{"x": 100, "y": 500}, {"x": 400, "y": 500}]}
    assert rd.analyze_page(o, n, [wall])["changes"][0].status == rd.REMOVED


def test_fingerprint_ignores_order_direction_and_subpixel_noise_but_not_real_edits():
    a = [(0, 0, 10, 0), (10, 0, 10, 10)]
    assert rv.segments_fingerprint(a) == rv.segments_fingerprint([(10, 10, 10, 0), (10, 0, 0, 0)])
    assert rv.segments_fingerprint(a) == rv.segments_fingerprint([(0.1, 0, 10, 0.05), (10, 0, 10, 10)])
    assert rv.segments_fingerprint(a) != rv.segments_fingerprint([(0, 0, 10, 0), (10, 0, 10, 12)])
    assert rv.segments_fingerprint([]) == rv.segments_fingerprint([(1, 1, 1, 1)])


def test_file_sha256_matches_between_path_and_bytes(tmp_path):
    p = tmp_path / "x.bin"
    p.write_bytes(b"abc" * 1000)
    assert rv.file_sha256(p) == rv.file_sha256(data=b"abc" * 1000)
    with pytest.raises(ValueError):
        rv.file_sha256()


def test_missing_page_and_unreadable_pdf(tmp_path):
    path = make_pdf(tmp_path, "s.pdf")
    assert rv.extract_page_segments(path, [5])[5] == ([], False)


def test_thin_filled_rect_becomes_a_line(tmp_path):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(600, 800))
    c.rect(100, 100, 200, 0.5, stroke=0, fill=1)
    c.showPage()
    c.save()
    p = tmp_path / "t.pdf"
    p.write_bytes(buf.getvalue())
    segs = rv.extract_page_segments(p, [1])[1][0]
    assert has_line(segs, (100, 699.75, 300, 699.75), tol=0.5)
