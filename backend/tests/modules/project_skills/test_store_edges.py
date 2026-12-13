"""Project skills store and rule logic: duplicate keys, no-op edits, reseed, empty input, access of another user."""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core import project_skills as hook
from app.modules.project_skills import logic, router
from app.modules.project_skills.models import ProjectSkillVersion
from app.modules.project_skills.schemas import SkillCreate, SkillUpdate
from app.modules.project_skills.service import ProjectSkillService
from app.modules.projects.models import Project
from tests._pg import transactional_session

NAMING = {
    "separator": "-",
    "fields": [{"name": "proj", "pattern": "[A-Z0-9]+"}, {"name": "kind", "allowed": ["DR", "SP"]}],
}


@pytest.fixture
async def session():
    async with transactional_session(disable_fks=True) as s:
        yield s


@pytest.fixture
async def project(session):
    p = Project(name="Skills edges", owner_id=uuid.uuid4(), country_code="DE")
    session.add(p)
    await session.flush()
    return p


def _create(project, key="naming", **kw):
    return SkillCreate(project_id=project.id, key=key, kind="naming", title="Naming", rule=NAMING, **kw)


async def test_duplicate_key_is_409_but_same_key_in_another_project_is_fine(session, project):
    svc = ProjectSkillService(session)
    await svc.create(_create(project), project.owner_id)
    with pytest.raises(HTTPException) as exc:
        await svc.create(_create(project), project.owner_id)
    assert exc.value.status_code == 409
    other = Project(name="Other", owner_id=uuid.uuid4())
    session.add(other)
    await session.flush()
    await svc.create(_create(other), other.owner_id)
    assert [r.key for r in await svc.list_skills(other.id)] == ["naming"]
    assert len(await svc.list_skills(project.id)) == 1


async def test_noop_update_keeps_version_and_real_update_adds_one(session, project):
    svc = ProjectSkillService(session)
    row = await svc.create(_create(project), project.owner_id)
    await svc.update(row, SkillUpdate(title="Naming", change_note="nothing"), project.owner_id)
    assert row.version == 1
    await svc.update(row, SkillUpdate(title="New title", is_active=False), project.owner_id)
    assert row.version == 2 and row.title == "New title" and row.is_active is False
    notes = [v.change_note for v in await svc.versions(row.id)]
    assert len(notes) == 2 and "created" in notes


async def test_inactive_skills_are_hidden_from_active_listing_and_context(session, project):
    svc = ProjectSkillService(session)
    row = await svc.create(_create(project), project.owner_id)
    await svc.update(row, SkillUpdate(is_active=False), project.owner_id)
    assert await svc.list_skills(project.id, active_only=True) == []
    assert await svc.context(project.id, query="naming", budget_tokens=1500) == ""


async def test_delete_removes_row_and_get_is_404(session, project):
    svc = ProjectSkillService(session)
    row = await svc.create(_create(project), project.owner_id)
    sid = row.id
    await svc.delete(row)
    with pytest.raises(HTTPException) as exc:
        await svc.get(sid)
    assert exc.value.status_code == 404
    assert (await svc.list_skills(project.id)) == []


async def test_seed_twice_skips_then_overwrite_updates_and_unknown_preset_is_404(session, project):
    svc = ProjectSkillService(session)
    first = await svc.seed(project.id, "iso19650", project.owner_id)
    assert first["created"] and not first["skipped"]
    again = await svc.seed(project.id, "iso19650", project.owner_id)
    assert not again["created"] and set(again["skipped"]) == set(first["created"])
    forced = await svc.seed(project.id, "iso19650", project.owner_id, overwrite=True)
    assert set(forced["updated"]) == set(first["created"])
    with pytest.raises(HTTPException) as exc:
        await svc.seed(project.id, "nope", project.owner_id)
    assert exc.value.status_code == 404


async def test_seed_without_preset_follows_project_country(session, project):
    out = await ProjectSkillService(session).seed(project.id, None, project.owner_id)
    assert out["preset"] == "DE"


async def test_version_rows_are_isolated_per_skill(session, project):
    svc = ProjectSkillService(session)
    a = await svc.create(_create(project, "a"), project.owner_id)
    b = await svc.create(_create(project, "b"), project.owner_id)
    await svc.update(a, SkillUpdate(title="A2"), project.owner_id)
    rows = (
        (await session.execute(select(ProjectSkillVersion).where(ProjectSkillVersion.skill_id == b.id))).scalars().all()
    )
    assert len(rows) == 1


# ── router access ───────────────────────────────────────────────────────────


def test_router_rejects_a_token_without_a_valid_user():
    for sub in (None, "", "not-a-uuid"):
        with pytest.raises(HTTPException) as exc:
            router._user({"sub": sub})
        assert exc.value.status_code == 401


async def test_another_users_skill_is_not_reachable(session, project, monkeypatch):
    row = await ProjectSkillService(session).create(_create(project), project.owner_id)
    seen = {}

    async def deny(project_id, user_id, sess):
        seen["args"] = (project_id, user_id)
        raise HTTPException(status_code=403, detail="no access")

    monkeypatch.setattr(router, "verify_project_access", deny)
    stranger = uuid.uuid4()
    with pytest.raises(HTTPException) as exc:
        await router._skill_in_reach(row.id, {"sub": str(stranger)}, session)
    assert exc.value.status_code == 403
    assert seen["args"] == (project.id, str(stranger))


# ── logic edges ─────────────────────────────────────────────────────────────


def test_check_name_empty_and_unconfigured():
    assert logic.check_name({}, "anything")["configured"] is False
    res = logic.check_name(NAMING, "")
    assert res["ok"] is False and res["violations"][0]["code"] == "field_count"
    res = logic.check_name(NAMING, "PRJ1-XX")
    assert [v["field"] for v in res["violations"]] == ["kind"]


def test_check_name_extension_ignored_and_suggestion_fixes_case():
    assert logic.check_name(NAMING, "PRJ1-DR.pdf")["ok"] is True
    res = logic.check_name(NAMING, "prj1_dr.PDF")
    assert res["ok"] is False and res["suggestion"] == "PRJ1-DR"


def test_bad_regex_in_rule_is_a_violation_not_a_crash():
    rule = {"fields": [{"name": "x", "pattern": "("}]}
    assert logic.check_name(rule, "abc")["ok"] is False


def test_check_sheets_empty_and_normalised():
    assert logic.check_sheets({}, ["A-101"])["configured"] is False
    rule = {"required_sheets": [{"code": "A-101"}, "A-102"]}
    res = logic.check_sheets(rule, ["a 101", "", "Z-9"])
    assert res["missing"] == ["A-102"] and res["extra"] == ["Z-9"] and res["delivered"] == 1
    assert logic.check_sheets(rule, [])["complete"] is False


def test_check_status_blank_unknown_state_and_suggestion():
    rule = {"by_state": {"wip": ["S0"], "shared": ["S1", "S2"]}}
    assert logic.check_status(rule, "wip", "")["ok"] is True
    assert logic.check_status(rule, "unknown", "S9") == {"ok": True, "allowed": [], "configured": False}
    res = logic.check_status(rule, "WIP", "s5")
    assert res["ok"] is False and res["suggestion"] == "S0"
    assert logic.check_status(rule, "shared", "s2")["ok"] is True


def test_try_skill_status_forms_and_unknown_kind():
    skill = {"kind": "status_codes", "rule": {"by_state": {"wip": ["S0"]}}}
    assert logic.try_skill(skill, "wip/S0")["ok"] is True
    assert logic.try_skill(skill, "S9", state="wip")["ok"] is False
    assert logic.try_skill({"kind": "weird"}, "x")["configured"] is False
    assert logic.try_skill({"kind": "sheet_set", "rule": {"required_sheets": ["A1"]}}, "A1, B2;C3")["extra"] == [
        "B2",
        "C3",
    ]


def test_render_context_empty_zero_budget_tiny_budget_and_unicode_query():
    skills = [{"key": "k1", "title": "Именование файлов", "instructions": "Файлы называются по ISO", "priority": 10}]
    assert logic.render_context([], "q", 1000) == ""
    assert logic.render_context(skills, "q", 0) == ""
    assert logic.render_context(skills, "q", 5) == ""
    out = logic.render_context(skills, "именование", 1500)
    assert "Именование файлов" in out and hook.estimate_tokens(out) <= 1500


def test_context_leaves_over_budget_skills_listed_by_key():
    skills = [{"key": f"k{i}", "title": "t" * 40, "instructions": "x" * 400, "priority": i} for i in range(6)]
    out = logic.render_context(skills, "", 400)
    assert hook.estimate_tokens(out) <= 400
    assert "Not shown here" in out


def test_find_norms_empty_query_limit_and_ignores_malformed():
    skills = [
        {
            "key": "n",
            "status": "ok",
            "rule": {"norms": [{"code": "ISO 19650", "title": "BIM"}, "bad", {"code": "DIN 276"}]},
        }
    ]
    assert len(logic.find_norms(skills, "")) == 2
    assert logic.find_norms(skills, "din")[0]["skill_key"] == "n"
    assert logic.find_norms(skills, "zzz") == []
    assert len(logic.find_norms(skills, "", limit=1)) == 1


def test_skills_budget_cap_and_zero():
    assert hook.skills_budget(None) == 1500
    assert hook.skills_budget(0) == 1500
    assert hook.skills_budget(1000) == 200
    assert hook.skills_budget(10**6) == 1500
    assert hook.estimate_tokens("") == 0
