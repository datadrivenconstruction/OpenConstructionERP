"""Panorama detection, the lossless GPS strip, walk geometry and the ``site_walks`` rules (no database)."""

from __future__ import annotations

import io
from datetime import date

import pytest

from app.core import panorama
from app.core.validation.engine import Severity, ValidationContext
from app.modules.photos import walk_logic as wl
from app.modules.photos import walks_validators as wv
from tests.modules.photos.test_logic import _jpeg

_XMP_ATTR = (
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF><rdf:Description '
    b'GPano:ProjectionType="equirectangular" GPano:PoseHeadingDegrees="93.5"/></rdf:RDF></x:xmpmeta>'
)
_XMP_ELEM = (
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF><rdf:Description>'
    b"<GPano:ProjectionType> cylindrical </GPano:ProjectionType></rdf:Description></rdf:RDF></x:xmpmeta>"
)


def _image(size: tuple[int, int], *, xmp: bytes | None = None, mode: str = "RGB", fmt: str = "JPEG") -> bytes:
    from PIL import Image

    img = Image.new(mode, size, 128 if mode == "L" else (120, 90, 60))
    buf = io.BytesIO()
    kwargs = {"xmp": xmp} if xmp else {}
    img.save(buf, format=fmt, **kwargs)
    return buf.getvalue()


# ── Detection ───────────────────────────────────────────────────────────


def test_xmp_projection_is_read_in_attribute_and_element_form() -> None:
    assert panorama.read_xmp_panorama(_XMP_ATTR) == {"projection": "equirectangular", "pose_heading_deg": 93.5}
    assert panorama.read_xmp_panorama(_XMP_ELEM) == {"projection": "cylindrical"}
    assert panorama.read_xmp_panorama(b"no packet here") == {}


def test_a_tagged_image_is_a_panorama_whatever_its_ratio() -> None:
    info = panorama.detect(_image((800, 600), xmp=_XMP_ATTR))
    assert (info.is_panorama, info.projection, info.source) == (True, "equirectangular", "xmp")
    assert info.pose_heading_deg == 93.5


def test_ratio_detection_needs_two_to_one_and_a_real_width() -> None:
    assert panorama.classify(6000, 3000, {}).source == "ratio"
    assert panorama.classify(6000, 3010, {}).is_panorama  # stitchers round to even pixel counts
    assert not panorama.classify(6000, 3200, {}).is_panorama
    assert not panorama.classify(2000, 1000, {}).is_panorama  # a 2:1 phone crop is not a sphere
    assert not panorama.classify(None, None, {}).is_panorama


def test_only_a_jpeg_panorama_gets_the_higher_pixel_cap() -> None:
    cap = 64 * 1024 * 1024
    jpeg = panorama.classify(16384, 8192, {}, "JPEG")
    png = panorama.classify(16384, 8192, {}, "PNG")
    flat = panorama.classify(9000, 7000, {}, "JPEG")
    assert panorama.allowed_pixels(jpeg, cap) == panorama.MAX_PANORAMA_PIXELS
    assert panorama.allowed_pixels(png, cap) == cap
    assert panorama.allowed_pixels(flat, cap) == cap


def test_a_large_panorama_previews_in_draft_mode() -> None:
    from PIL import Image

    content = _image((12000, 6000), mode="L")  # 72 MP: over the ordinary cap
    info = panorama.detect(content)
    assert info.is_panorama and info.width == 12000
    preview = panorama.render_preview(content)
    assert preview is not None
    with Image.open(io.BytesIO(preview)) as img:
        assert max(img.size) <= panorama.PREVIEW_MAX_SIDE
        assert img.size[0] == 2 * img.size[1]


def test_gps_is_stripped_without_touching_the_picture_or_the_xmp() -> None:
    from PIL import Image

    from app.core.match_service.extractors.photo import extract_exif_datetime, extract_exif_gps

    original = _jpeg(gps=(48.137, 11.575), taken="2026:10:30 08:15:00", size=(320, 160))
    with Image.open(io.BytesIO(original)) as img:
        exif = img.getexif()
        buf = io.BytesIO()
        img.save(buf, format="JPEG", exif=exif.tobytes(), xmp=_XMP_ATTR)
    tagged = buf.getvalue()
    stripped = panorama.strip_jpeg_exif_gps(tagged)
    assert stripped is not None
    assert extract_exif_gps(tagged) is not None
    assert extract_exif_gps(stripped) is None
    assert extract_exif_datetime(stripped) is not None
    assert panorama.read_xmp_panorama(stripped)["projection"] == "equirectangular"
    # Scan data is copied byte for byte: the tail after the start-of-scan marker is identical.
    assert tagged[tagged.rindex(b"\xff\xda") :] == stripped[stripped.rindex(b"\xff\xda") :]


def test_strip_leaves_non_jpeg_and_gps_free_files_alone() -> None:
    png = _image((40, 20), fmt="PNG")
    assert panorama.strip_jpeg_exif_gps(png) is None
    plain = _jpeg()
    assert panorama.strip_jpeg_exif_gps(plain) == plain


# ── Walk geometry ───────────────────────────────────────────────────────


def test_bearing_is_clockwise_from_sheet_up() -> None:
    assert wl.bearing_deg(0.5, 0.5, 0.5, 0.1) == pytest.approx(0.0)
    assert wl.bearing_deg(0.5, 0.5, 0.9, 0.5) == pytest.approx(90.0)
    assert wl.bearing_deg(0.5, 0.5, 0.5, 0.9) == pytest.approx(180.0)
    assert wl.bearing_deg(0.5, 0.5, 0.1, 0.5) == pytest.approx(270.0)


def test_hotspot_yaw_is_relative_to_the_capture_heading() -> None:
    points = [
        {"id": "a", "station": "P1", "x": 0.2, "y": 0.5, "heading_deg": 90.0},
        {"id": "b", "station": "P2", "x": 0.6, "y": 0.5, "heading_deg": None},
        {"id": "c", "station": "P3", "x": 0.6, "y": 0.1, "heading_deg": 0.0},
    ]
    first = wl.neighbours(points, 0)
    assert [h["role"] for h in first] == ["next"]
    assert first[0]["yaw_deg"] == pytest.approx(0.0)  # facing east, next point is east
    middle = wl.neighbours(points, 1)
    assert [(h["role"], h["station"]) for h in middle] == [("previous", "P1"), ("next", "P3")]
    assert middle[0]["bearing_deg"] == pytest.approx(270.0)
    assert middle[0]["yaw_deg"] == pytest.approx(-90.0)  # no heading: yaw equals the bearing, wrapped
    assert wl.view_bearing(350.0, 20.0) == pytest.approx(10.0)
    assert wl.view_bearing(None, 20.0) is None


def test_stations_and_reordering() -> None:
    assert wl.next_station([]) == "P1"
    assert wl.next_station(["P1", "P2", "Lobby"]) == "P3"
    assert wl.clean_station(" A-1 ") == "A-1"
    assert wl.clean_station("bad station") is None
    assert wl.reorder(["a", "b", "c"], ["c", "a", "b"]) == ["c", "a", "b"]
    assert wl.reorder(["a", "b", "c"], ["c", "a"]) is None
    assert wl.reorder(["a", "b"], ["a", "a"]) is None


def test_history_is_oldest_first_one_capture_per_walk() -> None:
    rows = [
        {"walk_id": "w2", "walk_date": date(2026, 11, 9), "created_at": "2"},
        {"walk_id": "w1", "walk_date": date(2026, 11, 2), "created_at": "1"},
        {"walk_id": "w2", "walk_date": date(2026, 11, 9), "created_at": "3"},
    ]
    assert [r["walk_id"] for r in wl.history(rows)] == ["w1", "w2"]


def test_walks_per_week_counts_iso_weeks() -> None:
    stats = wl.walks_per_week(
        [date(2026, 11, 2), date(2026, 11, 4), date(2026, 11, 10), date(2026, 10, 1)],
        date(2026, 11, 2),
        date(2026, 11, 15),
    )
    assert stats["count"] == 3
    assert stats["weeks"] == 2
    assert stats["average"] == 1.5
    assert stats["by_week"] == {"2026-11-02": 2, "2026-11-09": 1}


# ── Rule set ``site_walks`` ─────────────────────────────────────────────


def _ctx(points, status="in_progress") -> ValidationContext:
    return ValidationContext(data={"walk": {"id": "w", "status": status}, "points": points})


def _pt(pid, **kw):
    return {"id": pid, "station": pid.upper(), "x": 0.5, "y": 0.5, "heading_deg": 0.0, "photo": None, **kw}


@pytest.mark.asyncio
async def test_point_outside_the_sheet_is_an_error() -> None:
    results = await wv.PointOnSheet().validate(_ctx([_pt("a"), _pt("b", x=1.2), _pt("c", y=-0.1)]))
    assert [r.passed for r in results] == [True, False, False]
    assert results[1].severity == Severity.ERROR


@pytest.mark.asyncio
async def test_missing_heading_is_a_warning() -> None:
    results = await wv.HeadingPresent().validate(_ctx([_pt("a"), _pt("b", heading_deg=None)]))
    assert [r.passed for r in results] == [True, False]
    assert results[1].severity == Severity.WARNING


@pytest.mark.asyncio
async def test_uncaptured_point_weighs_more_once_the_walk_is_done() -> None:
    open_walk = await wv.PointCaptured().validate(_ctx([_pt("a")]))
    done_walk = await wv.PointCaptured().validate(_ctx([_pt("a")], status="completed"))
    assert open_walk[0].severity == Severity.INFO and not open_walk[0].passed
    assert done_walk[0].severity == Severity.WARNING


@pytest.mark.asyncio
async def test_small_or_flat_photos_are_flagged() -> None:
    small = {"id": "p", "is_panorama": True, "width": 2048, "height": 1024}
    sharp = {"id": "q", "is_panorama": True, "width": 8192, "height": 4096}
    flat = {"id": "r", "is_panorama": False, "width": 4000, "height": 3000}
    points = [_pt("a", photo=small), _pt("b", photo=sharp), _pt("c", photo=flat), _pt("d")]
    resolution = await wv.PanoramaResolution().validate(_ctx(points))
    assert [r.passed for r in resolution] == [False, True]
    is_pano = await wv.PhotoIsPanorama().validate(_ctx(points))
    assert [r.passed for r in is_pano] == [True, True, False]
