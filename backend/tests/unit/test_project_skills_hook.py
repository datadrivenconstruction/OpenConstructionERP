# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Core project-skills hook: provider registry, skills source, token estimate and budget."""

from __future__ import annotations

import uuid

import pytest

from app.core import project_skills as hook

PID = uuid.uuid4()


@pytest.fixture(autouse=True)
def _isolated_registry(monkeypatch):
    monkeypatch.setattr(hook, "_PROVIDERS", {})
    monkeypatch.setattr(hook, "_SOURCE", {})


async def test_no_providers_means_no_answers() -> None:
    assert await hook.call_skill_providers(None, PID, hook.OP_CHECK_NAME, {"name": "x"}) == []
    assert hook.skill_provider_names() == []


async def test_providers_answer_only_what_they_know_and_are_tagged() -> None:
    async def naming(session, project_id, op, args):
        if op != hook.OP_CHECK_NAME:
            return None
        return {"ok": args["name"].isupper(), "violations": []}

    async def norms(session, project_id, op, args):
        return {"norms": [{"code": "ISO 19650-2:2018"}]} if op == hook.OP_FIND_NORM else None

    hook.register_skill_provider("naming", naming)
    hook.register_skill_provider("norms", norms)
    answers = await hook.call_skill_providers(None, PID, hook.OP_CHECK_NAME, {"name": "abc"})
    assert answers == [{"ok": False, "violations": [], "provider": "naming"}]
    found = await hook.call_skill_providers(None, PID, hook.OP_FIND_NORM, {"query": "19650"})
    assert [a["provider"] for a in found] == ["norms"]
    hook.unregister_skill_provider("norms")
    assert hook.skill_provider_names() == ["naming"]


async def test_a_broken_provider_is_skipped_not_fatal() -> None:
    async def broken(session, project_id, op, args):
        raise RuntimeError("module half installed")

    async def fine(session, project_id, op, args):
        return {"rules": [{"key": "k", "title": "t", "text": "x"}]}

    hook.register_skill_provider("broken", broken)
    hook.register_skill_provider("fine", fine)
    answers = await hook.call_skill_providers(None, PID, hook.OP_RULES)
    assert [a["provider"] for a in answers] == ["fine"]


async def test_context_is_empty_without_a_source_or_project() -> None:
    assert await hook.build_skills_context(None, PID, query="q") == ""

    class Source:
        async def context(self, session, project_id, *, query, budget_tokens):
            return f"rules for {query} within {budget_tokens}"

        async def entries(self, session, project_id):
            return [{"key": "naming"}]

    hook.register_skills_source(Source())
    assert await hook.build_skills_context(None, None, query="q") == ""
    assert await hook.build_skills_context(None, str(PID), query="q", budget_tokens=100) == "rules for q within 100"
    assert await hook.skill_entries(None, PID) == [{"key": "naming"}]
    hook.register_skills_source(None)
    assert await hook.skill_entries(None, PID) == []


async def test_a_failing_source_never_fails_the_run() -> None:
    class Broken:
        async def context(self, *a, **k):
            raise RuntimeError("db gone")

        async def entries(self, *a, **k):
            raise RuntimeError("db gone")

    hook.register_skills_source(Broken())
    assert await hook.build_skills_context(None, PID) == ""
    assert await hook.skill_entries(None, PID) == []


def test_token_estimate_is_conservative_for_non_latin_scripts() -> None:
    assert hook.estimate_tokens("") == 0
    assert hook.estimate_tokens("abcd" * 10) == 10
    # Cyrillic costs twice per character what Latin does.
    assert hook.estimate_tokens("абвг" * 10) == 20


def test_budget_is_a_fifth_of_the_run_cap_and_capped() -> None:
    assert hook.skills_budget(8_000) == 1_500
    assert hook.skills_budget(5_000) == 1_000
    assert hook.skills_budget(None) == hook.MAX_CONTEXT_TOKENS
