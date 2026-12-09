# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pinned on-device OCR model bundle: manifest, hosting and the server page-read fallback."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.modules.takeoff import ocr_models as om
from app.modules.takeoff import ocr_router

REPO = Path(__file__).resolve().parents[3]
TS_MODELS = REPO / "frontend/src/features/takeoff/lib/ocr/models.ts"


def _pb_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _pb_field(num: int, wire: int, payload: bytes) -> bytes:
    body = _pb_varint(len(payload)) + payload if wire == 2 else payload
    return _pb_varint(num << 3 | wire) + body


def _fake_onnx(character: str) -> bytes:
    """A ModelProto with a graph blob and one metadata entry, enough for the metadata walker."""
    entry = _pb_field(1, 2, b"character") + _pb_field(2, 2, character.encode())
    return _pb_field(1, 0, _pb_varint(8)) + _pb_field(7, 2, b"\x00" * 300) + _pb_field(14, 2, entry)


def test_manifest_is_complete_and_pinned() -> None:
    entries = om.models()
    scripts = {m.script for m in entries if m.kind == "rec"}
    assert {"latin", "eslav", "cyrillic", "arabic", "ch", "korean", "th", "el", "devanagari", "ta", "te"} <= scripts
    assert {m.kind for m in entries} == {"det", "cls", "rec", "chars"}
    for m in entries:
        assert re.fullmatch(r"[0-9a-f]{64}", m.sha256), m.file
        assert m.size > 0
        assert om.by_file(m.file) == m
        if m.kind != "chars":
            assert m.upstream.startswith("https://"), m.file
    for rec in (m for m in entries if m.kind == "rec"):
        assert rec.classes > 100
        chars = next(c for c in entries if c.kind == "chars" and c.script == rec.script)
        assert chars.file == rec.file.replace(".onnx", ".chars.json")
    manifest = om.load_manifest()
    assert manifest["license"] == "Apache-2.0"


def test_frontend_pins_equal_backend_pins() -> None:
    ts = TS_MODELS.read_text(encoding="utf-8")
    rows = re.findall(r"file: '([^']+)', sha256: '([0-9a-f]{64})', size: (\d+)", ts)
    assert {r[0]: (r[1], int(r[2])) for r in rows} == {m.file: (m.sha256, m.size) for m in om.models()}


def test_by_file_rejects_paths_and_unknown_names() -> None:
    assert om.by_file("../../etc/passwd") is None
    assert om.by_file("det_ppocrv5_mobile.onnx/../x") is None
    assert om.by_file("nope.onnx") is None
    assert om.by_file("") is None


def test_onnx_metadata_and_chars_roundtrip() -> None:
    data = _fake_onnx('!\n"\n#\n')
    assert om.onnx_metadata(data) == {"character": '!\n"\n#\n'}
    # trailing newline stands for the space class
    assert om.chars_from_onnx(data) == ["!", '"', "#", " "]
    assert om.chars_from_onnx(_fake_onnx("a\nb")) == ["a", "b", " "]
    with pytest.raises(ValueError):
        om.chars_from_onnx(_pb_field(1, 0, _pb_varint(8)))


def test_chars_serialisation_is_canonical() -> None:
    chars = ["а", "b", " "]
    assert om.chars_bytes(chars) == '["а","b"," "]'.encode()


def _tmp_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, payload: bytes) -> om.OcrModel:
    model = om.OcrModel(
        id="t",
        kind="det",
        file="t.onnx",
        sha256=hashlib.sha256(payload).hexdigest(),
        size=len(payload),
        upstream="https://example.invalid/t.onnx",
    )
    monkeypatch.setenv("OE_OCR_MODEL_DIR", str(tmp_path))
    return model


def test_ensure_serves_only_matching_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model = _tmp_model(tmp_path, monkeypatch, b"good-bytes")
    (tmp_path / "t.onnx").write_bytes(b"good-bytes")
    assert om.ensure(model, allow_fetch=False) == tmp_path / "t.onnx"
    (tmp_path / "t.onnx").write_bytes(b"tampered!!")
    assert om.ensure(model, allow_fetch=False) is None


def test_ensure_fetches_once_and_discards_a_wrong_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model = _tmp_model(tmp_path, monkeypatch, b"good-bytes")
    calls: list[str] = []

    def fake_download(url: str, dest: Path, limit: int) -> None:
        calls.append(url)
        dest.write_bytes(b"good-bytes" if len(calls) == 1 else b"evil-bytes")

    monkeypatch.setattr(om, "_download", fake_download)
    path = om.ensure(model, allow_fetch=True)
    assert path is not None and path.read_bytes() == b"good-bytes"
    assert om.ensure(model, allow_fetch=True) == path
    assert len(calls) == 1  # second call hit the verified copy
    path.unlink()
    assert om.ensure(model, allow_fetch=True) is None  # wrong bytes are discarded, never served
    assert not (tmp_path / "t.onnx").exists()


def test_autofetch_can_be_switched_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model = _tmp_model(tmp_path, monkeypatch, b"x")
    monkeypatch.setenv("OE_OCR_MODEL_AUTOFETCH", "0")
    monkeypatch.setattr(om, "_download", lambda *a: pytest.fail("must not download"))
    assert om.ensure(model) is None


def test_download_refuses_plain_http_and_oversize(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        om._download("http://example.invalid/m.onnx", tmp_path / "m", 10)


def test_chars_file_is_derived_from_the_recognition_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    onnx = _fake_onnx("x\ny\n")
    rec = om.OcrModel(
        id="r",
        kind="rec",
        file="r.onnx",
        sha256=hashlib.sha256(onnx).hexdigest(),
        size=len(onnx),
        script="zz",
        classes=4,
        upstream="https://example.invalid/r",
    )
    chars_payload = om.chars_bytes(["x", "y", " "])
    chars = om.OcrModel(
        id="r_c",
        kind="chars",
        file="r.chars.json",
        sha256=hashlib.sha256(chars_payload).hexdigest(),
        size=len(chars_payload),
        script="zz",
    )
    monkeypatch.setattr(om, "models", lambda: [rec, chars])
    (tmp_path / "r.onnx").write_bytes(onnx)
    path = om.ensure(chars, tmp_path, allow_fetch=True)
    assert path is not None and json.loads(path.read_text(encoding="utf-8")) == ["x", "y", " "]


def test_model_endpoint_serves_verified_file_with_immutable_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _tmp_model(tmp_path, monkeypatch, b"good-bytes")
    (tmp_path / "t.onnx").write_bytes(b"good-bytes")
    monkeypatch.setattr(om, "by_file", lambda name: model if name == "t.onnx" else None)
    resp = asyncio.run(ocr_router.get_ocr_model("t.onnx"))
    assert resp.headers["etag"] == f'"{model.sha256}"'
    assert "immutable" in resp.headers["cache-control"]
    with pytest.raises(HTTPException) as unknown:
        asyncio.run(ocr_router.get_ocr_model("../secret"))
    assert unknown.value.status_code == 404
    (tmp_path / "t.onnx").write_bytes(b"tampered!!")
    monkeypatch.setenv("OE_OCR_MODEL_AUTOFETCH", "0")
    with pytest.raises(HTTPException) as missing:
        asyncio.run(ocr_router.get_ocr_model("t.onnx"))
    assert missing.value.status_code == 404


def test_page_read_is_throttled_per_user() -> None:
    ocr_router._recent.clear()
    for _ in range(ocr_router._PAGE_OCR_PER_MINUTE):
        ocr_router._throttle("u1")
    with pytest.raises(HTTPException) as exc:
        ocr_router._throttle("u1")
    assert exc.value.status_code == 429
    ocr_router._throttle("u2")  # other users are unaffected
    ocr_router._recent.clear()


def test_language_codes_map_to_tesseract_packs() -> None:
    assert ocr_router._tesseract_langs(["ru", "en-GB", "xx"]) == ["rus", "eng"]
    assert ocr_router._tesseract_langs(["xx"]) == ["eng"]
    assert "ukr" in ocr_router._tesseract_langs(["uk"])


def test_page_words_need_the_optional_engine(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import sys

    from app.modules.documents.sheet_ocr import OcrUnavailable, ocr_page_words

    monkeypatch.setitem(sys.modules, "pytesseract", None)
    with pytest.raises(OcrUnavailable):
        ocr_page_words(tmp_path / "x.pdf", 0)
    with pytest.raises(OcrUnavailable):
        ocr_page_words(tmp_path / "x.pdf", 10_000)


def test_page_words_group_words_into_lines_with_pixel_boxes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import sys
    import types
    from contextlib import contextmanager

    from PIL import Image

    from app.core import pdf_reader
    from app.modules.documents import sheet_ocr

    seen: dict[str, object] = {}

    class Rendered:
        def pil(self) -> Image.Image:
            return Image.new("L", (200, 100), 255)

    class Page:
        rect = types.SimpleNamespace(x0=0, y0=0, x1=842, y1=595)

        def render(self, dpi: int, **_: object) -> Rendered:
            seen["dpi"] = dpi
            return Rendered()

        def close(self) -> None:
            pass

    class Doc:
        page_count = 1

        def __getitem__(self, i: int) -> Page:
            return Page()

    @contextmanager
    def fake_open(_: Path):  # type: ignore[no-untyped-def]
        yield Doc()

    fake = types.SimpleNamespace(
        Output=types.SimpleNamespace(DICT="dict"),
        get_languages=lambda config="": ["eng", "rus"],
        image_to_data=lambda image, lang, output_type: {
            "text": ["Scale", "1:100", "", "Wall"],
            "conf": ["96", "91", "-1", "88"],
            "left": [10, 70, 0, 10],
            "top": [5, 5, 0, 40],
            "width": [50, 40, 0, 45],
            "height": [12, 12, 0, 12],
            "block_num": [1, 1, 1, 1],
            "par_num": [1, 1, 1, 1],
            "line_num": [1, 1, 1, 2],
        },
    )
    monkeypatch.setitem(sys.modules, "pytesseract", fake)
    monkeypatch.setattr(pdf_reader, "open_pdf", fake_open)
    out = sheet_ocr.ocr_page_words(tmp_path / "a.pdf", 0, ["eng", "rus"])
    assert out["width"] == 200 and out["height"] == 100
    assert out["px_per_unit"] == pytest.approx(seen["dpi"] / 72.0)
    assert [w["text"] for w in out["words"]] == ["Scale", "1:100", "Wall"]
    assert [w["line"] for w in out["words"]] == [0, 0, 1]
    assert out["words"][0]["bbox"] == [10, 5, 60, 17] and out["words"][0]["conf"] == 0.96
