"""A team restriction on an interface removes it from every register read."""

from __future__ import annotations

import pytest

from app.modules.interface_management.models import InterfaceAction, InterfaceRecord
from app.modules.interface_management.service import InterfaceManagementService
from tests.unit.teams.conftest import make_membership, make_project, make_restriction, make_team, make_user

pytestmark = pytest.mark.asyncio


async def _arrange(session):
    owner = await make_user(session, role="editor")
    member = await make_user(session, role="viewer")
    outsider = await make_user(session, role="viewer")
    project = await make_project(session, owner.id)
    open_if = InterfaceRecord(project_id=project.id, reference="IF-001", title="Open")
    secret_if = InterfaceRecord(project_id=project.id, reference="IF-002", title="Parties only")
    session.add_all([open_if, secret_if])
    await session.flush()
    session.add(InterfaceAction(project_id=project.id, interface_id=secret_if.id, description="Agree"))
    await session.flush()
    team = await make_team(session, project.id)
    await make_membership(session, team.id, member.id)
    await make_restriction(session, team.id, entity_type="interface", entity_id=str(secret_if.id))
    return project, owner, member, outsider, open_if, secret_if


async def _refs(service, project_id):
    return sorted(r.reference for r in await service.list_interfaces(project_id))


async def test_outsider_does_not_see_a_restricted_interface(session) -> None:
    project, _owner, _member, outsider, open_if, secret_if = await _arrange(session)
    service = InterfaceManagementService(session)
    await service.scope_to_viewer(project.id, outsider.id)
    assert await _refs(service, project.id) == ["IF-001"]
    assert await service.get_interface(project.id, secret_if.id) is None
    assert await service.list_actions(project.id) == []
    assert (await service.build_register(project.id))["total"] == 1


async def test_team_member_and_owner_see_it(session) -> None:
    project, owner, member, _outsider, _open_if, _secret_if = await _arrange(session)
    for viewer in (member, owner):
        service = InterfaceManagementService(session)
        await service.scope_to_viewer(project.id, viewer.id)
        assert await _refs(service, project.id) == ["IF-001", "IF-002"]
