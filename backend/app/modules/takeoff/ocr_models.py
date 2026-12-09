# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pinned model files for on-device (browser and desktop) sheet OCR.

The browser runs text detection, orientation and recognition models with
onnxruntime-web. This module names those files (``ocr_models.json``: upstream
URL, sha256, size, licence) and hosts them from disk. Hosting is same origin,
so the desktop app works offline and nothing is fetched from a third party
while a person reads a sheet; the server never runs the models.

A file is served only when its bytes match the pin. A missing file is fetched
once from the pinned upstream URL (``OE_OCR_MODEL_AUTOFETCH=0`` turns that off
for air-gapped installs; run ``python -m app.modules.takeoff.ocr_models fetch``
where there is network, then copy the directory or ship it in the installer).

Recognition models carry their character list as ONNX metadata, which the
browser runtime cannot read, so the fetch step extracts it once into
``<model>.chars.json`` (pinned too).

Provenance: PP-OCRv5 mobile weights by the PaddleOCR authors (Apache-2.0),
exported to ONNX by the RapidOCR project (Apache-2.0, release v3.10.0).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MANIFEST_PATH = Path(__file__).with_name("ocr_models.json")

# Hard stop against a broken mirror that streams without end; the biggest pinned
# file is ~16.6 MB.
_MAX_BYTES = 64 * 1024 * 1024
_FETCH_LOCK = threading.Lock()


@dataclass(frozen=True)
class OcrModel:
    """One pinned file of the OCR bundle."""

    id: str
    kind: str  # det | cls | rec | chars
    file: str
    sha256: str
    size: int
    script: str = ""
    classes: int = 0
    upstream: str = ""


def load_manifest() -> dict[str, Any]:
    """The parsed ``ocr_models.json``."""
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def models() -> list[OcrModel]:
    """Every pinned file, in manifest order."""
    return [
        OcrModel(**{k: v for k, v in m.items() if k in OcrModel.__annotations__}) for m in load_manifest()["models"]
    ]


def by_file(name: str) -> OcrModel | None:
    """The pinned entry for a served file name, or ``None`` (also for any name with a path in it)."""
    if not name or name != Path(name).name:
        return None
    return next((m for m in models() if m.file == name), None)


def model_dir() -> Path:
    """Directory the files live in: ``OE_OCR_MODEL_DIR`` or ``<data dir>/ocr_models``."""
    override = os.environ.get("OE_OCR_MODEL_DIR", "").strip()
    if override:
        return Path(override)
    from app.core.storage import resolve_data_dir  # noqa: PLC0415

    return resolve_data_dir() / "ocr_models"


def autofetch_enabled() -> bool:
    """Whether a missing model may be downloaded from its pinned upstream URL."""
    return os.environ.get("OE_OCR_MODEL_AUTOFETCH", "1").strip().lower() not in {"0", "false", "no", "off"}


def sha256_file(path: Path) -> str:
    """Hex sha256 of a file, read in chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_valid(path: Path, model: OcrModel) -> bool:
    """True when ``path`` is a regular file with the pinned size and sha256."""
    try:
        return (
            path.is_file()
            and not path.is_symlink()
            and path.stat().st_size == model.size
            and (sha256_file(path) == model.sha256)
        )
    except OSError:
        return False


# ── character list from the ONNX metadata ───────────────────────────────


def _varint(buf: bytes, pos: int) -> tuple[int, int]:
    shift = 0
    value = 0
    while True:
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7


def onnx_metadata(data: bytes) -> dict[str, str]:
    """``metadata_props`` of an ONNX ``ModelProto`` (field 14), without the onnx package.

    Walks the top-level protobuf fields only; weights live inside the graph
    message, which is skipped by length.
    """
    out: dict[str, str] = {}
    pos = 0
    end = len(data)
    while pos < end:
        tag, pos = _varint(data, pos)
        field, wire = tag >> 3, tag & 7
        if wire == 0:
            _, pos = _varint(data, pos)
        elif wire == 1:
            pos += 8
        elif wire == 5:
            pos += 4
        elif wire == 2:
            length, pos = _varint(data, pos)
            if field == 14:
                entry = data[pos : pos + length]
                key = value = ""
                p = 0
                while p < len(entry):
                    t, p = _varint(entry, p)
                    n, p = _varint(entry, p)
                    text = entry[p : p + n].decode("utf-8")
                    p += n
                    if t >> 3 == 1:
                        key = text
                    elif t >> 3 == 2:
                        value = text
                out[key] = value
            pos += length
        else:
            raise ValueError(f"unsupported protobuf wire type {wire}")
    return out


def chars_from_onnx(data: bytes) -> list[str]:
    """CTC character list of a recognition model: index ``i`` is class ``i + 1`` (class 0 is blank).

    The upstream list ends with a newline that stands for the space class, so
    the list is the lines without the trailing empty one, plus the space.
    """
    raw = onnx_metadata(data).get("character")
    if raw is None:
        raise ValueError("model has no 'character' metadata")
    lines = raw.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [*lines, " "]


def chars_bytes(chars: list[str]) -> bytes:
    """Canonical serialisation of a character list (what the pin hashes)."""
    return json.dumps(chars, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


# ── fetch ────────────────────────────────────────────────────────────────


def _download(url: str, dest: Path, limit: int) -> None:
    if not url.startswith("https://"):
        raise ValueError("model URLs must be https")
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "openconstructionerp-ocr-models"})  # noqa: S310
    got = 0
    with urllib.request.urlopen(req, timeout=60) as resp, tmp.open("wb") as fh:  # noqa: S310
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            got += len(chunk)
            if got > limit:
                tmp.unlink(missing_ok=True)
                raise ValueError("model download exceeds its pinned size")
            fh.write(chunk)
    tmp.replace(dest)


def ensure(model: OcrModel, directory: Path | None = None, *, allow_fetch: bool | None = None) -> Path | None:
    """Path of a verified file, fetching it from the pinned upstream when allowed; ``None`` if unavailable.

    A ``chars`` entry is derived from its recognition model's metadata.
    """
    directory = directory or model_dir()
    path = directory / model.file
    if is_valid(path, model):
        return path
    allow = autofetch_enabled() if allow_fetch is None else allow_fetch
    if not allow:
        return None
    with _FETCH_LOCK:
        if is_valid(path, model):
            return path
        directory.mkdir(parents=True, exist_ok=True)
        try:
            if model.kind == "chars":
                rec = next((m for m in models() if m.kind == "rec" and m.script == model.script), None)
                rec_path = ensure(rec, directory, allow_fetch=allow) if rec else None
                if rec_path is None:
                    return None
                path.write_bytes(chars_bytes(chars_from_onnx(rec_path.read_bytes())))
            else:
                _download(model.upstream, path, min(_MAX_BYTES, model.size))
        except Exception:  # noqa: BLE001 - offline, DNS, disk: the caller reports "unavailable"
            logger.warning("OCR model %s could not be fetched", model.file, exc_info=True)
            path.unlink(missing_ok=True)
            return None
        if not is_valid(path, model):
            logger.error("OCR model %s does not match its pinned sha256; discarded", model.file)
            path.unlink(missing_ok=True)
            return None
    return path


def status(directory: Path | None = None) -> list[dict[str, Any]]:
    """Per file: whether a verified copy is on disk now (no network)."""
    directory = directory or model_dir()
    return [{"id": m.id, "file": m.file, "present": is_valid(directory / m.file, m)} for m in models()]


def build_manifest(directory: Path, upstream_dir: Path) -> dict[str, Any]:
    """Rebuild ``ocr_models.json`` from verified upstream files (maintainer tool, run when bumping models)."""
    prior = {m["id"]: m for m in load_manifest()["models"]} if MANIFEST_PATH.exists() else {}
    entries: list[dict[str, Any]] = []
    for model_id, entry in prior.items():
        if entry["kind"] == "chars":
            continue
        src = upstream_dir / entry["upstream"].rsplit("/", 1)[-1]
        entry = {**entry, "sha256": sha256_file(src), "size": src.stat().st_size}
        entries.append(entry)
        if entry["kind"] == "rec":
            chars = chars_bytes(chars_from_onnx(src.read_bytes()))
            entry["classes"] = len(json.loads(chars)) + 1
            entries.append(
                {
                    "id": f"{model_id}_chars",
                    "kind": "chars",
                    "file": entry["file"].replace(".onnx", ".chars.json"),
                    "script": entry["script"],
                    "sha256": hashlib.sha256(chars).hexdigest(),
                    "size": len(chars),
                }
            )
    head = {k: v for k, v in load_manifest().items() if k != "models"}
    return {**head, "models": entries}


def _main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "status"
    if cmd == "fetch":
        failed = 0
        for m in models():
            ok = ensure(m, allow_fetch=True) is not None
            failed += not ok
            print(("ok     " if ok else "FAILED ") + m.file)
        return 1 if failed else 0
    if cmd == "status":
        for row in status():
            print(("present " if row["present"] else "missing ") + row["file"])
        return 0
    print("usage: python -m app.modules.takeoff.ocr_models [status|fetch]")
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
