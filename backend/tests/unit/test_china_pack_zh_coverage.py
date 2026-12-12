# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The zh bundle has no English fallbacks, and the decoration glossary is well formed."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
GLOSSARY = REPO / "packs/china-gbt50500/src/openconstructionerp_china_gbt50500/glossary/decoration_terms.json"
_CJK = re.compile(r"[\u4e00-\u9fff]")


def test_the_zh_frontend_bundle_misses_no_english_key() -> None:
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        from i18n import Bundle  # type: ignore[import-not-found]
    finally:
        sys.path.pop(0)
    en, zh = Bundle("en"), Bundle("zh")
    missing = [key for _, key in en.order if key not in zh.index]
    assert missing == []


def test_the_zh_backend_catalogue_leaves_no_notification_or_pdf_string_in_english() -> None:
    en = json.loads((REPO / "backend/locales/en.json").read_text(encoding="utf-8"))
    zh = json.loads((REPO / "backend/locales/zh.json").read_text(encoding="utf-8"))

    def flat(node: dict, prefix: str = "") -> dict[str, str]:
        out: dict[str, str] = {}
        for key, value in node.items():
            path = f"{prefix}.{key}" if prefix else key
            out.update(flat(value, path) if isinstance(value, dict) else {path: str(value)})
        return out

    fen, fzh = flat(en), flat(zh)
    prose = [
        k
        for k in fen
        if k.startswith(("document_forms.boq_pdf.", "document_catalogue.notification_templates.dispatch."))
    ]
    prose = [k for k in prose if re.search(r"[A-Za-z]{3}", re.sub(r"\{[^}]*\}", "", fen[k]))]
    assert [k for k in prose if k not in fzh or not _CJK.search(fzh[k])] == []


def test_the_decoration_glossary_is_unique_and_chinese() -> None:
    data = json.loads(GLOSSARY.read_text(encoding="utf-8"))
    terms = data["terms"]
    assert len(terms) >= 60
    english = [t["en"].strip().lower() for t in terms]
    assert len(english) == len(set(english))
    assert all(_CJK.search(t["zh"]) for t in terms)
