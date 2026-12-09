"""Work wanted (``scope.json``, ``ddc-scope/1``): parse a file and compare two of them.

The ERP computes the comparison itself from the stored files of a revision and its parent, so ``diff.json``
stays as it is and a comparison never depends on what an editor wrote about itself.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

SCOPE_SCHEMA = "ddc-scope/1"
SCOPE_PATH = "scope.json"
SECTIONS = ("intents", "facts", "places")


class _Open(BaseModel):
    # Newer editors may add fields; a comparison only needs uids and the content.
    model_config = ConfigDict(extra="allow")


class Subject(_Open):
    kind: str
    key: str = ""
    part: str | None = None


class Intent(_Open):
    uid: str = Field(min_length=1, max_length=64)
    text: str = ""
    lang: str = ""
    author: str | None = None
    done: bool = False
    on: list[Subject] = Field(default_factory=list)
    except_: list[Subject] = Field(default_factory=list, alias="except")


class Fact(_Open):
    uid: str = Field(min_length=1, max_length=64)
    subject: Subject
    moment: Literal["always", "before", "after"] = "always"
    name: str
    value: Any = None
    range: list[Any] | None = None
    unit: str | None = None
    source: Literal["entered", "drawn", "document", "assumed", "extracted"]
    evidence: Any = None
    confirmed_by: str | None = None
    confirmed_at: str | None = None
    counts: bool = True


class Place(_Open):
    uid: str = Field(min_length=1, max_length=64)
    label: str = ""


class ScopeDoc(BaseModel):
    model_config = ConfigDict(extra="allow")

    schema_: Literal["ddc-scope/1"] = Field(alias="schema")
    intents: list[Intent] = Field(default_factory=list)
    facts: list[Fact] = Field(default_factory=list)
    places: list[Place] = Field(default_factory=list)


class ScopeRejected(ValueError):
    """The file is not a ``ddc-scope/1`` document."""


def parse(raw: bytes | str | dict[str, Any]) -> ScopeDoc:
    """Read a ``scope.json``; duplicate uids within one section are refused."""
    try:
        data = json.loads(raw) if isinstance(raw, (bytes, str)) else raw
        doc = ScopeDoc.model_validate(data)
    except (ValueError, ValidationError) as exc:
        raise ScopeRejected(str(exc)) from exc
    for name in SECTIONS:
        uids = [x.uid for x in getattr(doc, name)]
        if len(uids) != len(set(uids)):
            raise ScopeRejected(f"duplicate uid in {name}")
    return doc


def _by_uid(doc: ScopeDoc | None, section: str) -> dict[str, dict[str, Any]]:
    if doc is None:
        return {}
    return {x.uid: x.model_dump(mode="json", by_alias=True) for x in getattr(doc, section)}


def compare(parent: ScopeDoc | None, child: ScopeDoc | None) -> dict[str, dict[str, list[str]]]:
    """``{section: {added, removed, changed}}`` as sorted uid lists; no parent file means everything is added."""
    out: dict[str, dict[str, list[str]]] = {}
    for section in SECTIONS:
        old, new = _by_uid(parent, section), _by_uid(child, section)
        out[section] = {
            "added": sorted(new.keys() - old.keys()),
            "removed": sorted(old.keys() - new.keys()),
            "changed": sorted(u for u in new.keys() & old.keys() if new[u] != old[u]),
        }
    return out


def scope_path(manifest: dict[str, Any] | None) -> str | None:
    """Path of the scope file a revision carries, by role or by its fixed name."""
    for f in (manifest or {}).get("files", []):
        if f.get("role") == "scope" or f.get("path") == SCOPE_PATH:
            return f.get("path")
    return None
