"""Group (section) image inheritance for BOQ lines without their own image (issue #601)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.modules.boq.position_images import ImageRow, group_image_fallback, image_id_of

S1, S2, A, B, C, D = (uuid.uuid4() for _ in range(6))
IMG_S1, IMG_S2, IMG_B = (uuid.uuid4() for _ in range(3))


def _rows(s2_image=IMG_S2):
    return [
        ImageRow(S1, None, IMG_S1, True),
        ImageRow(S2, S1, s2_image, True),
        ImageRow(A, S1, None, False),
        ImageRow(B, S2, IMG_B, False),
        ImageRow(C, S2, None, False),
        ImageRow(D, None, None, False),
    ]


def test_line_inherits_nearest_section_image():
    fb = group_image_fallback(_rows())
    assert fb[A] == IMG_S1
    assert fb[C] == IMG_S2


def test_own_image_overrides_and_sections_are_not_filled():
    fb = group_image_fallback(_rows())
    assert B not in fb and S1 not in fb and S2 not in fb
    assert image_id_of(SimpleNamespace(id=B, image_document_id=IMG_B), fb) == IMG_B


def test_falls_through_to_outer_section_and_top_level_line_gets_nothing():
    fb = group_image_fallback(_rows(s2_image=None))
    assert fb[C] == IMG_S1
    assert D not in fb


def test_cycle_does_not_hang():
    x, y, line = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    rows = [ImageRow(x, y, None, True), ImageRow(y, x, None, True), ImageRow(line, x, None, False)]
    assert group_image_fallback(rows) == {}


def test_image_id_of_without_fallback():
    assert image_id_of(SimpleNamespace(id=A, image_document_id=None), None) is None
    assert image_id_of(SimpleNamespace(id=A, image_document_id=None), {A: IMG_S1}) == IMG_S1
