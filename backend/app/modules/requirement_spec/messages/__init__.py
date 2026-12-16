# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Locale-scoped message bundle for the requirement specification module (falls back to English)."""

from __future__ import annotations

from pathlib import Path

from app.core.validation.messages import MessageBundle

DEFAULT_LOCALE = "en"
_bundle = MessageBundle(messages_dir=Path(__file__).parent)


def translate(key: str, locale: str = DEFAULT_LOCALE, **params: object) -> str:
    """Resolve a message key for ``locale`` with ``str.format`` params."""
    return _bundle.translate(key, locale=locale, **params)


__all__ = ["translate"]
