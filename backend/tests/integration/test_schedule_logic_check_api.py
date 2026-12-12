"""Integration: the model-derived logic check and its link proposal, on PostgreSQL.

* the check reads the schedule, its links and a model of the same project and
  reports the pipe installed before the wall it passes through;
* a model of another project is refused (no cross-project element leak);
* a finding becomes a ``schedule.add_link`` proposal: nothing is written until
  it is applied, undo removes a link it created and restores one it changed,
  and a link that would close a loop is refused.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.modules.bim_hub.models import BIMElement, BIMModel
from app.modules.erp_chat.actions.service import ChatActionService
from app.modules.schedule.logic_check_router import ProposeLinkRequest, get_logic_check, propose_link
from app.modules.schedule.models import Activity, ScheduleRelationship
from app.modules.schedule.schemas import ActivityCreate, ScheduleCreate
from app.modules.schedule.service import ScheduleService
from tests._pg import transactional_session


def _bbox(x0, y0, z0, x1, y1, z1):  # noqa: ANN001, ANN202
    return {"min_x": x0, "min_y": y0, "min_z": z0, "max_x": x1, "max_y": y1, "max_z": z1}


async def _site(session):  # noqa: ANN001, ANN202
    from app.modules.projects.models import Project
    from app.modules.users.models import User

    user = User(
        email=f"lc-{uuid.uuid4().hex[:8]}@logic.io",
        hashed_password="x",
        full_name="Planner",
        role="admin",
        is_active=True,
    )
    session.add(user)
    await session.flush()
    project = Project(name="Logic", owner_id=user.id)
    other = Project(name="Elsewhere", owner_id=user.id)
    session.add_all([project, other])
    await session.flush()
    service = ScheduleService(session)
    schedule = await service.create_schedule(
        ScheduleCreate(project_id=project.id, name="Main", start_date="2027-03-01")
    )
    model = BIMModel(project_id=project.id, name="Building", status="ready")
    foreign = BIMModel(project_id=other.id, name="Other", status="ready")
    session.add_all([model, foreign])
    await session.flush()
    wall = BIMElement(
        model_id=model.id, stable_id="w", element_type="IfcWall", storey="L1", bounding_box=_bbox(0, 0, 0, 10, 0.2, 3)
    )
    pipe = BIMElement(
        model_id=model.id,
        stable_id="p",
        element_type="IfcPipeSegment",
        storey="L1",
        bounding_box=_bbox(4, -0.5, 1, 4.1, 0.7, 1.1),
    )
    session.add_all([wall, pipe])
    await session.flush()
    walls = await service.create_activity(
        ActivityCreate(schedule_id=schedule.id, name="Walls L1", start_date="2027-03-01", end_date="2027-03-20")
    )
    pipes = await service.create_activity(
        ActivityCreate(schedule_id=schedule.id, name="Pipes L1", start_date="2027-03-10", end_date="2027-03-15")
    )
    for act, el in ((walls, wall), (pipes, pipe)):
        row = await session.get(Activity, act.id)
        row.bim_element_ids = [str(el.id)]
    await session.flush()
    return user, schedule, model, foreign, walls.id, pipes.id


async def _edge(session, schedule_id, pred, succ):  # noqa: ANN001, ANN202
    return (
        await session.execute(
            select(ScheduleRelationship.relationship_type, ScheduleRelationship.lag_days).where(
                ScheduleRelationship.schedule_id == schedule_id,
                ScheduleRelationship.predecessor_id == pred,
                ScheduleRelationship.successor_id == succ,
            )
        )
    ).one_or_none()


@pytest.mark.asyncio
async def test_check_finds_the_pipe_before_its_wall_and_refuses_a_foreign_model() -> None:
    async with transactional_session(disable_fks=True) as session:
        user, schedule, model, foreign, walls, pipes = await _site(session)
        res = await get_logic_check(schedule.id, session, str(user.id), model_version_id=model.id)
        assert res.elements == 2 and res.linked_elements == 2
        assert [
            (f.kind, f.rule, f.predecessor_activity_id, f.successor_activity_id, f.days_early) for f in res.findings
        ] == [("sequence_conflict", "penetrates", str(walls), str(pipes), 11)]
        assert [(r.room, r.conflicts) for r in res.rooms] == [("L1", 1)]
        with pytest.raises(HTTPException) as exc:
            await get_logic_check(schedule.id, session, str(user.id), model_version_id=foreign.id)
        assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_truncated_result_is_flagged_and_keeps_the_room_counts_of_all_findings(monkeypatch) -> None:
    from app.modules.schedule import logic_check_router

    monkeypatch.setattr(logic_check_router, "MAX_FINDINGS", 0)
    async with transactional_session(disable_fks=True) as session:
        user, schedule, model, _foreign, _walls, _pipes = await _site(session)
        res = await get_logic_check(schedule.id, session, str(user.id), model_version_id=model.id)
        assert (res.total_findings, res.truncated, len(res.findings)) == (1, True, 0)
        assert [(r.room_id, r.conflicts) for r in res.rooms] == [("level:L1", 1)]


@pytest.mark.asyncio
async def test_a_proposed_link_applies_undoes_and_refuses_a_loop() -> None:
    async with transactional_session(disable_fks=True) as session:
        user, schedule, _model, _foreign, walls, pipes = await _site(session)
        proposed = await propose_link(
            schedule.id,
            ProposeLinkRequest(predecessor_activity_id=walls, successor_activity_id=pipes),
            session,
            str(user.id),
        )
        assert proposed.status == "proposed"
        assert await _edge(session, schedule.id, walls, pipes) is None  # nothing written yet

        svc = ChatActionService(session)
        viewer = await svc.viewer(user.id)
        await svc.apply(proposed.action_id, viewer)
        assert tuple(await _edge(session, schedule.id, walls, pipes)) == ("FS", 0)

        # The reverse link would close a loop.
        with pytest.raises(HTTPException) as loop:
            await propose_link(
                schedule.id,
                ProposeLinkRequest(predecessor_activity_id=pipes, successor_activity_id=walls),
                session,
                str(user.id),
            )
        assert loop.value.status_code == 409

        await svc.revert(proposed.action_id, viewer)
        assert await _edge(session, schedule.id, walls, pipes) is None


@pytest.mark.asyncio
async def test_undo_restores_a_link_that_existed_before() -> None:
    async with transactional_session(disable_fks=True) as session:
        user, schedule, _model, _foreign, walls, pipes = await _site(session)
        session.add(
            ScheduleRelationship(
                schedule_id=schedule.id, predecessor_id=walls, successor_id=pipes, relationship_type="SS", lag_days=2
            )
        )
        await session.flush()
        proposed = await propose_link(
            schedule.id,
            ProposeLinkRequest(predecessor_activity_id=walls, successor_activity_id=pipes),
            session,
            str(user.id),
        )
        svc = ChatActionService(session)
        viewer = await svc.viewer(user.id)
        await svc.apply(proposed.action_id, viewer)
        assert tuple(await _edge(session, schedule.id, walls, pipes)) == ("FS", 0)
        await svc.revert(proposed.action_id, viewer)
        assert tuple(await _edge(session, schedule.id, walls, pipes)) == ("SS", 2)


@pytest.mark.asyncio
async def test_reviewed_rooms_are_shared_audited_and_reversible() -> None:
    from app.core.audit_log import ActivityLog
    from app.modules.schedule.logic_check_router import ReviewMarkRequest, mark_reviewed

    async with transactional_session(disable_fks=True) as session:
        user, schedule, model, foreign, _walls, _pipes = await _site(session)
        marked = await mark_reviewed(
            schedule.id, ReviewMarkRequest(model_version_id=model.id, room="L1"), session, str(user.id)
        )
        assert [(r.room, r.reviewed_by, r.reviewed_by_name) for r in marked] == [("L1", user.id, "Planner")]
        again = await mark_reviewed(
            schedule.id, ReviewMarkRequest(model_version_id=model.id, room="L1"), session, str(user.id)
        )
        assert len(again) == 1  # idempotent

        res = await get_logic_check(schedule.id, session, str(user.id), model_version_id=model.id)
        assert [r.room for r in res.reviewed] == ["L1"]

        cleared = await mark_reviewed(
            schedule.id, ReviewMarkRequest(model_version_id=model.id, room="L1", reviewed=False), session, str(user.id)
        )
        assert cleared == []
        actions = (
            (
                await session.execute(
                    select(ActivityLog.action).where(ActivityLog.entity_type == "schedule_logic_review")
                )
            )
            .scalars()
            .all()
        )
        assert sorted(actions) == ["created", "deleted"]
        with pytest.raises(HTTPException) as exc:
            await mark_reviewed(
                schedule.id, ReviewMarkRequest(model_version_id=foreign.id, room="L1"), session, str(user.id)
            )
        assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_a_schedule_change_reuses_the_model_pass() -> None:
    from app.modules.schedule import logic_check_router as lcr

    lcr._PAIRS_CACHE.clear()
    async with transactional_session(disable_fks=True) as session:
        user, schedule, model, _foreign, walls, pipes = await _site(session)
        first = await get_logic_check(schedule.id, session, str(user.id), model_version_id=model.id)
        assert first.model_pass_cached is False
        row = await session.get(Activity, pipes)
        row.start_date = "2027-03-25"
        row.end_date = "2027-03-26"
        await session.flush()
        second = await get_logic_check(schedule.id, session, str(user.id), model_version_id=model.id)
        assert second.model_pass_cached is True
        assert [f.kind for f in second.findings] == ["missing_logic"]


@pytest.mark.asyncio
async def test_a_changed_model_recomputes_instead_of_serving_stale_pairs() -> None:
    from app.modules.schedule import logic_check_router as lc

    lc._PAIRS_CACHE.clear()
    async with transactional_session(disable_fks=True) as session:
        user, schedule, model, _foreign, _walls, _pipes = await _site(session)
        first = await get_logic_check(schedule.id, session, str(user.id), model_version_id=model.id)
        assert len(first.findings) == 1 and first.model_pass_cached is False
        pipe = (await session.execute(select(BIMElement).where(BIMElement.stable_id == "p"))).scalar_one()
        pipe.bounding_box = _bbox(40, 40, 1, 40.1, 40.1, 1.1)  # moved away from the wall, same element count
        await session.flush()
        again = await get_logic_check(schedule.id, session, str(user.id), model_version_id=model.id)
        assert again.model_pass_cached is False and again.findings == []
    lc._PAIRS_CACHE.clear()


@pytest.mark.asyncio
async def test_embedded_dependencies_count_when_the_relationship_table_is_empty() -> None:
    async with transactional_session(disable_fks=True) as session:
        user, schedule, model, _foreign, walls, pipes = await _site(session)
        pipe_act = await session.get(Activity, pipes)
        pipe_act.start_date, pipe_act.end_date = "2027-03-25", "2027-03-30"
        pipe_act.dependencies = [{"activity_id": str(walls), "type": "FS", "lag_days": 0}]
        await session.flush()
        res = await get_logic_check(schedule.id, session, str(user.id), model_version_id=model.id)
        assert res.findings == []


@pytest.mark.asyncio
async def test_a_concurrent_mark_of_the_same_room_is_not_an_error(monkeypatch) -> None:  # noqa: ANN001
    from app.modules.schedule import logic_check_router as lcr
    from app.modules.schedule.logic_review_models import ScheduleLogicReview

    async with transactional_session(disable_fks=True) as session:
        user, schedule, model, _foreign, _walls, _pipes = await _site(session)
        session.add(
            ScheduleLogicReview(
                schedule_id=schedule.id,
                project_id=schedule.project_id,
                model_id=model.id,
                room="L1",
                reviewed_by=user.id,
            )
        )
        await session.flush()

        async def _lost_race(*_a, **_k):  # noqa: ANN002, ANN003
            return None  # the select ran before the teammate's insert became visible

        monkeypatch.setattr(lcr, "_existing_review", _lost_race)
        marked = await lcr.mark_reviewed(
            schedule.id, lcr.ReviewMarkRequest(model_version_id=model.id, room="L1"), session, str(user.id)
        )
        assert [r.room for r in marked] == ["L1"]


@pytest.mark.asyncio
async def test_a_room_name_with_edge_spaces_is_marked_under_its_exact_name() -> None:
    from app.modules.schedule.logic_check_router import ReviewMarkRequest, mark_reviewed

    async with transactional_session(disable_fks=True) as session:
        user, schedule, model, _foreign, _walls, _pipes = await _site(session)
        marked = await mark_reviewed(
            schedule.id, ReviewMarkRequest(model_version_id=model.id, room="Room 101 "), session, str(user.id)
        )
        assert [r.room for r in marked] == ["Room 101 "]


@pytest.mark.asyncio
async def test_the_review_route_needs_schedule_update_and_a_teammate_sees_the_mark() -> None:
    from app.dependencies import RequirePermission
    from app.modules.schedule.logic_check_router import ReviewMarkRequest, logic_check_router, mark_reviewed
    from app.modules.users.models import User

    route = next(
        r
        for r in logic_check_router.routes
        if getattr(r, "path", "").endswith("/logic-check/reviewed") and "PUT" in r.methods
    )
    gates = [d.dependency for d in route.dependencies if isinstance(d.dependency, RequirePermission)]
    assert [g.permission for g in gates] == ["schedule.update"]
    with pytest.raises(HTTPException) as exc:
        await gates[0]({"sub": "v", "role": "viewer", "permissions": ["schedule.read"]})
    assert exc.value.status_code == 403
    await gates[0]({"sub": "e", "role": "editor", "permissions": ["schedule.update"]})

    async with transactional_session(disable_fks=True) as session:
        user, schedule, model, _foreign, _walls, _pipes = await _site(session)
        mate = User(
            email=f"mate-{uuid.uuid4().hex[:8]}@logic.io",
            hashed_password="x",
            full_name="Mate",
            role="admin",
            is_active=True,
        )
        session.add(mate)
        await session.flush()
        await mark_reviewed(schedule.id, ReviewMarkRequest(model_version_id=model.id, room="L1"), session, str(user.id))
        seen = await get_logic_check(schedule.id, session, str(mate.id), model_version_id=model.id)
        assert [(r.room, r.reviewed_by_name) for r in seen.reviewed] == [("L1", "Planner")]


@pytest.mark.asyncio
async def test_a_capped_payload_keeps_the_true_total(monkeypatch) -> None:  # noqa: ANN001
    from app.modules.schedule import logic_check_router as lcr

    lcr._PAIRS_CACHE.clear()
    async with transactional_session(disable_fks=True) as session:
        user, schedule, model, _foreign, _walls, _pipes = await _site(session)
        service = ScheduleService(session)
        wall = BIMElement(
            model_id=model.id,
            stable_id="w2",
            element_type="IfcWall",
            storey="L2",
            bounding_box=_bbox(0, 0, 5, 10, 0.2, 8),
        )
        pipe = BIMElement(
            model_id=model.id,
            stable_id="p2",
            element_type="IfcPipeSegment",
            storey="L2",
            bounding_box=_bbox(4, -0.5, 6, 4.1, 0.7, 6.1),
        )
        session.add_all([wall, pipe])
        await session.flush()
        w2 = await service.create_activity(
            ActivityCreate(schedule_id=schedule.id, name="Walls L2", start_date="2027-03-01", end_date="2027-03-20")
        )
        p2 = await service.create_activity(
            ActivityCreate(schedule_id=schedule.id, name="Pipes L2", start_date="2027-03-10", end_date="2027-03-15")
        )
        for act, el in ((w2, wall), (p2, pipe)):
            (await session.get(Activity, act.id)).bim_element_ids = [str(el.id)]
        await session.flush()
        monkeypatch.setattr(lcr, "MAX_FINDINGS", 1)
        res = await get_logic_check(schedule.id, session, str(user.id), model_version_id=model.id)
        assert res.total_findings == 2
        # the cap holds and the true total stays visible, so the client can say the list is partial
        assert len(res.findings) == 1
        assert {r.room for r in res.rooms} == {"L1", "L2"}


@pytest.mark.asyncio
async def test_a_blank_room_is_refused_and_marks_are_capped(monkeypatch) -> None:  # noqa: ANN001
    from pydantic import ValidationError

    from app.modules.schedule import logic_check_router as lcr

    with pytest.raises(ValidationError):
        lcr.ReviewMarkRequest(model_version_id=uuid.uuid4(), room="   ")
    monkeypatch.setattr(lcr, "MAX_REVIEWED_ROOMS", 1)
    async with transactional_session(disable_fks=True) as session:
        user, schedule, model, _foreign, _walls, _pipes = await _site(session)
        await lcr.mark_reviewed(
            schedule.id, lcr.ReviewMarkRequest(model_version_id=model.id, room="A"), session, str(user.id)
        )
        with pytest.raises(HTTPException) as exc:
            await lcr.mark_reviewed(
                schedule.id, lcr.ReviewMarkRequest(model_version_id=model.id, room="B"), session, str(user.id)
            )
        assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_a_foreign_predecessor_looks_the_same_as_a_missing_one() -> None:
    async with transactional_session(disable_fks=True) as session:
        user, schedule, _model, _foreign, walls, pipes = await _site(session)
        codes = []
        for pred in (uuid.uuid4(), walls):
            other = await ScheduleService(session).create_schedule(
                ScheduleCreate(project_id=schedule.project_id, name="Second", start_date="2027-03-01")
            )
            foreign = await ScheduleService(session).create_activity(
                ActivityCreate(schedule_id=other.id, name="Elsewhere", start_date="2027-03-01", end_date="2027-03-02")
            )
            pred = foreign.id if pred == walls else pred
            with pytest.raises(HTTPException) as exc:
                await propose_link(
                    schedule.id,
                    ProposeLinkRequest(predecessor_activity_id=pred, successor_activity_id=pipes),
                    session,
                    str(user.id),
                )
            codes.append((exc.value.status_code, exc.value.detail))
        assert codes[0] == codes[1] and codes[0][0] == 404


def test_the_assistant_is_offered_the_link_tool_with_its_undo_hint() -> None:
    from app.modules.erp_chat.actions import labels, registry

    spec = registry.get_spec_for_tool("propose_schedule_link")
    assert spec is not None and spec.action_type == "schedule.add_link"
    assert any(d["name"] == "propose_schedule_link" for d in registry.tool_definitions())
    assert f"{labels.REVERT_HINT_PREFIX}schedule_link" == spec.revert_hint_key(None)  # type: ignore[arg-type]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("override", "code"),
    [
        ({"relationship_type": "XX"}, "link_type"),
        ({"lag_days": 99999}, "validation_error"),
        ({"lag_days": "abc"}, "validation_error"),
        ({"selfie": True}, "link_self"),
        ({"successor_activity_id": str(uuid.uuid4())}, "activity_not_found"),
    ],
)
async def test_the_link_tool_refuses_bad_arguments(override, code) -> None:
    from app.modules.erp_chat.actions.base import ActionError

    async with transactional_session(disable_fks=True) as session:
        user, schedule, _model, _foreign, walls, pipes = await _site(session)
        args = {"predecessor_activity_id": str(walls), "successor_activity_id": str(pipes)}
        if override.pop("selfie", False):
            args["successor_activity_id"] = str(walls)
        args.update(override)
        with pytest.raises(ActionError) as exc:
            await ChatActionService(session).propose(
                tool_name="propose_schedule_link", args=args, user_id=user.id, project_id=schedule.project_id
            )
        assert exc.value.code == code


@pytest.mark.asyncio
async def test_an_edited_proposal_is_rebuilt_and_applied_with_the_new_type_and_lag() -> None:
    async with transactional_session(disable_fks=True) as session:
        user, schedule, _model, _foreign, walls, pipes = await _site(session)
        svc = ChatActionService(session)
        viewer = await svc.viewer(user.id)
        action = await svc.propose(
            tool_name="propose_schedule_link",
            args={"predecessor_activity_id": str(walls), "successor_activity_id": str(pipes)},
            user_id=user.id,
            project_id=schedule.project_id,
        )
        await svc.patch(action.id, viewer, {"relationship_type": "SS", "lag_days": 3})
        await svc.apply(action.id, viewer)
        assert tuple(await _edge(session, schedule.id, walls, pipes)) == ("SS", 3)


@pytest.mark.asyncio
async def test_a_legacy_label_mark_moves_to_the_room_id_and_clears_with_it() -> None:
    from app.modules.schedule.logic_check_router import ReviewMarkRequest, mark_reviewed

    async with transactional_session(disable_fks=True) as session:
        user, schedule, model, _foreign, _walls, _pipes = await _site(session)
        res = await get_logic_check(schedule.id, session, str(user.id), model_version_id=model.id)
        assert [(r.room, r.room_id) for r in res.rooms] == [("L1", "level:L1")]
        await mark_reviewed(schedule.id, ReviewMarkRequest(model_version_id=model.id, room="L1"), session, str(user.id))
        moved = await mark_reviewed(
            schedule.id,
            ReviewMarkRequest(model_version_id=model.id, room="L1", room_id="level:L1"),
            session,
            str(user.id),
        )
        assert [r.room for r in moved] == ["level:L1"]
        cleared = await mark_reviewed(
            schedule.id,
            ReviewMarkRequest(model_version_id=model.id, room="L1", room_id="level:L1", reviewed=False),
            session,
            str(user.id),
        )
        assert cleared == []
