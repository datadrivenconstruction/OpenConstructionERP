# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""How the texts of an offer relate to the text library they came from.

``offer.texts`` keys a standard text by its kind and a custom block by ``custom:<hex id>``. A block taken from
the library carries the id of its library row in the key; a block written on the offer carries a random one.
An entry with source ``offer`` was written or edited on this offer and is never replaced from the library.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from typing import Any

from app.modules.offers.pack import TEXT_KINDS

CUSTOM_KIND = "custom"
MAX_CUSTOM_BLOCKS = 12
DEFAULT_POSITION = "conditions"

_CUSTOM_KEY = re.compile(r"^custom:([0-9a-f]{32})$")


def custom_key(block_id: uuid.UUID) -> str:
    return f"{CUSTOM_KIND}:{block_id.hex}"


def custom_id(key: str) -> uuid.UUID | None:
    """The id inside a custom block's key, ``None`` for a standard text or a malformed key."""
    match = _CUSTOM_KEY.match(key)
    return uuid.UUID(match.group(1)) if match else None


def custom_entry(block: Any, source: str) -> dict[str, Any]:
    """The offer's snapshot of a custom library block."""
    return {
        "source": source,
        "body": block.body,
        "block_id": str(block.id),
        "title": block.name,
        "position": block.position,
    }


def digest(entry: dict[str, Any]) -> str:
    """Names one exact wording, so only what somebody was shown is taken over."""
    parts = (str(entry.get(k) or "") for k in ("title", "position", "body"))
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:24]


def library_changes(
    texts: dict[str, Any], current: dict[str, dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """``(changes, kept)`` between a draft's texts and what the library holds for them now.

    ``current`` has one entry per text the library knows. A change replaces a text the draft took over
    unedited; a kept text differs too, but was edited on the offer.
    """
    changes: list[dict[str, Any]] = []
    kept: list[dict[str, str]] = []
    for kind, new in current.items():
        old = texts.get(kind) or {"source": "company", "body": ""}
        if digest(old) == digest(new):
            continue
        title = str(old.get("title") or new.get("title") or "")
        if old.get("source") == "offer":
            kept.append({"kind": kind, "title": title})
            continue
        changes.append(
            {
                "kind": kind,
                "title": title,
                "old_title": str(old.get("title") or ""),
                "new_title": str(new.get("title") or ""),
                "old_position": str(old.get("position") or ""),
                "new_position": str(new.get("position") or ""),
                "old_body": str(old.get("body") or ""),
                "new_body": str(new.get("body") or ""),
                "new_source": new.get("source") or "company",
                "digest": digest(new),
            }
        )
    return changes, kept


def custom_after(texts: dict[str, Any], position: str) -> list[tuple[str, str]]:
    """``(title, text)`` of the custom blocks printed after a standard text; blocks without text do not print."""
    return [
        (str(entry.get("title") or ""), str(entry.get("resolved") or ""))
        for key, entry in texts.items()
        if custom_id(key)
        and (entry.get("position") if entry.get("position") in TEXT_KINDS else DEFAULT_POSITION) == position
        and str(entry.get("resolved") or "").strip()
    ]
