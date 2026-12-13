"""One reader for the code a BOQ position carries under a classification standard.

A classification is a map of standard name to code. The standard name is the
key the classification registry, the standard picker and the rules agree on
(``bc3``, ``din276``, ``gb50500``). Older data and one importer used other
spellings; every reader goes through :func:`classification_code` so a code
stored under any known spelling is found, and writers use the canonical key.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

# Canonical key -> older spellings still present in stored data, most specific first.
LEGACY_KEY_ALIASES: Mapping[str, tuple[str, ...]] = {
    "bc3": ("bc3_code",),
    "gb50500": ("gbt50500",),
}

# Keys that hold a code of no particular standard; consulted only when asked.
GENERIC_KEYS: tuple[str, ...] = ("code",)


def classification_keys(standard: str) -> tuple[str, ...]:
    """The canonical key followed by its legacy spellings."""
    return (standard, *LEGACY_KEY_ALIASES.get(standard, ()))


def classification_of(source: Any) -> Mapping[str, Any]:
    """The classification map of a position dict, or ``source`` itself when it is one."""
    if isinstance(source, Mapping) and "classification" in source:
        source = source.get("classification")
    return source if isinstance(source, Mapping) else {}


def classification_code(source: Any, standard: str, *, allow_generic: bool = False) -> str:
    """The trimmed code ``source`` carries for ``standard``, or ``""``.

    ``source`` is a position dict (with a ``classification`` entry) or the
    classification map itself. With ``allow_generic`` the untyped ``code`` key
    is the last resort.
    """
    cls = classification_of(source)
    keys = classification_keys(standard) + (GENERIC_KEYS if allow_generic else ())
    for key in keys:
        value = cls.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def with_classification_code(classification: Mapping[str, Any] | None, standard: str, code: str) -> dict[str, Any]:
    """A copy of ``classification`` with ``code`` under the canonical key and no legacy twin."""
    out = {k: v for k, v in (classification or {}).items() if k not in LEGACY_KEY_ALIASES.get(standard, ())}
    out[standard] = code
    return out
