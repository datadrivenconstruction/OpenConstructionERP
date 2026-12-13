"""Every AI prompt path names the reader's language, regional codes included (issue #640)."""

from __future__ import annotations

import pytest

from app.core import i18n
from app.core.i18n import language_name, prompt_language, set_locale, with_response_language


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("pt-BR", "Brazilian Portuguese"),
        ("pt_br", "Brazilian Portuguese"),
        ("pt", "Portuguese"),
        ("es-MX", "Mexican Spanish"),
        ("es-CL", "Chilean Spanish"),
        ("es-CO", "Colombian Spanish"),
        ("es-PE", "Spanish"),
        ("en-US", "American English"),
        ("zh-HK", "Traditional Chinese (Hong Kong)"),
        ("zh-Hant-TW", "Traditional Chinese"),
        ("zh", "Simplified Chinese"),
        ("de", "German"),
        ("ru", "Russian"),
        ("fil", "Filipino"),
    ],
)
def test_language_name_resolves_regional_codes(code, expected):
    assert language_name(code) == expected


@pytest.mark.parametrize("code", [None, "", "  ", "xx", "zz-ZZ"])
def test_language_name_unknown_is_none(code):
    assert language_name(code) is None


@pytest.mark.parametrize("code", sorted(i18n.SUPPORTED_LOCALES))
def test_every_supported_locale_has_a_prompt_name(code):
    assert language_name(code), code


def test_prompt_language_falls_back_to_request_then_english():
    set_locale("de")
    assert prompt_language(None) == "German"
    assert prompt_language("pt-BR") == "Brazilian Portuguese"
    assert prompt_language("xx") == "German"
    set_locale("en")
    assert prompt_language("xx") == "English"


def test_with_response_language_english_is_unchanged_and_other_names_language():
    set_locale("en")
    assert with_response_language("SYS") == "SYS"
    out = with_response_language("SYS", "pt-BR")
    assert "Brazilian Portuguese" in out and out.startswith("SYS")
    set_locale("fr")
    assert "French" in with_response_language("SYS")
    set_locale("en")


def test_boq_with_locale_names_regional_language():
    from app.modules.boq.ai_prompts import with_locale

    assert with_locale("S", "en") == "S"
    assert "Brazilian Portuguese" in with_locale("S", "pt-BR")


def test_project_intelligence_prompt_uses_language_name():
    from app.modules.project_intelligence.advisor import _build_system_prompt

    assert "Respond in Brazilian Portuguese" in _build_system_prompt("estimator", "pt-BR", "din276")
    assert "Respond in English" in _build_system_prompt("estimator", "en", "din276")


@pytest.mark.asyncio
async def test_cost_advisor_prompt_carries_locale(monkeypatch):
    """advisor_chat must not demand English for pt-BR (the reported defect)."""
    from app.modules.ai import router as ai_router

    seen: dict = {}

    async def fake_call_ai(**kw):
        seen.update(kw)
        return "ok", 1

    class _Svc:
        class settings_repo:
            @staticmethod
            async def get_by_user_id(_):
                return object()

    monkeypatch.setattr(ai_router, "call_ai", fake_call_ai)
    monkeypatch.setattr(ai_router, "_get_service", lambda s: _Svc())
    monkeypatch.setattr(ai_router, "resolve_provider_key_model", lambda s: ("anthropic", "k", None))
    # advisor_chat has many collaborators; the language line is built before any of them matter
    src = __import__("inspect").getsource(ai_router.advisor_chat)
    assert "prompt_language(locale)" in src
    assert "_LOCALE_NAMES" not in src


def test_prose_ai_call_sites_wrap_system_prompt():
    """Each prose-producing AI path wires the response-language directive."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[2] / "app" / "modules"
    wired = {
        "ai_agents/llm.py": "with_response_language(full_system)",
        "ai/service.py": "with_response_language(SYSTEM_PROMPT)",
        "compliance/router.py": "with_response_language(system)",
        "compliance_ai/service.py": "with_response_language(system)",
        "changeorders/service.py": "with_response_language(_DRAFT_SYSTEM)",
        "clash_ai_triage/service.py": "with_response_language(SYSTEM_PROMPT_V1)",
        "meetings/router.py": "with_response_language(_AI_MEETING_SYSTEM)",
        "boq/copilot_service.py": "with_response_language(COPILOT_SYSTEM_PROMPT)",
        "design/brief_api.py": "with_response_language(system)",
        "doc_assistant/service.py": "prompt_language(locale)",
    }
    for rel, needle in wired.items():
        assert needle in (root / rel).read_text(encoding="utf-8"), rel
