# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The printed specification sheet of a release and the BOQ items on it, on PostgreSQL.

Worked example: fire door T-01 has 14 requirements linked, 2 of them suggestions nobody confirmed. Version 2
prints 12 lines, 3 BOQ items, 9 passed, 1 failed and 2 not verified, and keeps printing the same 12 lines
after a requirement changed.
"""

from __future__ import annotations

import uuid
from typing import Any

import pypdfium2 as pdfium
import pytest
from sqlalchemy import select

from app.modules.boq.models import BOQ, Position
from app.modules.requirement_spec.models import Release, Target
from app.modules.requirement_spec.service import RequirementSpecService
from app.modules.requirements.models import Requirement, RequirementPositionLink, RequirementSet
from tests.modules.requirement_spec.test_resolution_and_xlsx import (  # noqa: F401 - fixtures
    PREFIX,
    _client,
    _permissions_registered,
    _project,
    _user,
    session,
)

pytestmark = pytest.mark.asyncio


async def _door(session: Any, pid: uuid.UUID, actor: uuid.UUID) -> dict[str, Any]:  # noqa: F811
    """T-01 with 14 requirements (2 unconfirmed AI suggestions), 3 priced BOQ items and version 2 released."""
    svc = RequirementSpecService(session)
    rset = RequirementSet(project_id=pid, name="Doors")
    session.add(rset)
    await session.flush()
    reqs = [
        Requirement(
            requirement_set_id=rset.id,
            entity="Door",
            attribute=f"property_{n:02d}",
            constraint_type="min",
            constraint_value=str(300 + n),
            unit="mm",
            priority="must",
            verification_method="inspection",
            source_ref=f"spec.pdf p.{n}",
        )
        for n in range(1, 15)
    ]
    boq = BOQ(project_id=pid, name="Main bill")
    session.add_all([*reqs, boq])
    await session.flush()
    items = [
        Position(
            boq_id=boq.id,
            ordinal=f"08.0{n}",
            description=f"Fire door leaf {n}",
            unit="pcs",
            quantity="77",
            unit_rate="1234.56",
            total="95061.12",
            sort_order=n,
        )
        for n in range(1, 4)
    ]
    session.add_all(items)
    await session.flush()
    article = await svc.create_article(pid, actor, code="T-01", title="Fire door")
    for r in reqs[:12]:
        await svc.link_target(pid, article.id, actor, requirement_id=r.id)
    await svc.release_article(pid, article.id, actor, "first issue")
    reqs[0].constraint_value = "350"
    for r in reqs[12:]:
        await svc.link_target(pid, article.id, actor, requirement_id=r.id, link_source="ai", confidence=0.6)
    second = await svc.release_article(pid, article.id, actor, "second issue")
    for n, r in enumerate(reqs[:10]):
        await svc.record_verification(
            pid,
            article.id,
            actor,
            requirement_id=r.id,
            method="inspection",
            outcome="pass" if n < 9 else "fail",
        )
    for r, item in zip(reqs[:3], items, strict=True):
        await svc.link_boq_item(pid, article.id, r.id, item.id, actor)
    return {"svc": svc, "article": article, "second": second, "reqs": reqs, "items": items, "boq": boq}


def _pages(pdf: bytes) -> list[str]:
    with pdfium.PdfDocument(pdf) as doc:
        return [page.get_textpage().get_text_range().replace("\r\n", "\n") for page in doc]


async def test_the_worked_example_prints_the_frozen_release(session: Any) -> None:  # noqa: F811
    user = await _user(session, "admin")
    pid = await _project(session, user)
    door = await _door(session, pid, user.id)
    data = await door["svc"].release_sheet(pid, door["second"].id)
    assert (data["version_no"], len(data["lines"]), len(data["boq_items"])) == (2, 12, 3)
    assert data["counts"] == {"pass": 9, "fail": 1, "waived": 0, "pending": 0, "unverified": 2}
    assert data["stale"] is False

    door["reqs"][0].constraint_value = "999"
    await session.flush()
    after = await door["svc"].release_sheet(pid, door["second"].id)
    assert after["lines"] == data["lines"]
    assert after["stale"] is True


async def test_no_money_and_no_quantity_reach_the_sheet(session: Any) -> None:  # noqa: F811
    user = await _user(session, "admin")
    pid = await _project(session, user)
    door = await _door(session, pid, user.id)
    async with _client(session, user, "admin") as c:
        r = await c.get(f"{PREFIX}/projects/{pid}/releases/{door['second'].id}/sheet.pdf")
        found = (await c.get(f"{PREFIX}/projects/{pid}/boq-items", params={"q": "leaf 2"})).json()
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf"
    text = "\n".join(_pages(r.content))
    assert "Fire door leaf 3" in text and "08.02" in text and "at least 350 mm" in text
    data = await door["svc"].release_sheet(pid, door["second"].id)
    for secret in ("1234", "95061", "77"):
        assert secret not in text
        assert secret not in str([data["lines"], data["boq_items"]])
    assert set(data["boq_items"][0]) == {"ordinal", "description", "unit", "boq_name"}
    assert [(i["ordinal"], sorted(i)) for i in found["items"]] == [
        ("08.02", ["boq_name", "description", "ordinal", "position_id", "unit"])
    ]


async def test_a_superseded_release_says_so_on_every_page(session: Any) -> None:  # noqa: F811
    user = await _user(session, "admin")
    pid = await _project(session, user)
    door = await _door(session, pid, user.id)
    first = (
        await session.execute(select(Release).where(Release.article_id == door["article"].id, Release.version_no == 1))
    ).scalar_one()
    # Enough lines to run over several pages.
    lines = first.snapshot["lines"]
    first.snapshot = {**first.snapshot, "lines": lines * 8}
    await session.flush()
    async with _client(session, user, "admin") as c:
        r = await c.get(f"{PREFIX}/projects/{pid}/releases/{first.id}/sheet.pdf")
        current = await c.get(f"{PREFIX}/projects/{pid}/releases/{door['second'].id}/sheet.pdf")
    pages = _pages(r.content)
    assert len(pages) > 1
    assert all("Superseded by version 2" in p for p in pages)
    assert "at least 301 mm" in "".join(pages)
    assert "Superseded" not in "".join(_pages(current.content))


async def test_an_ai_link_is_not_printed_until_a_person_links_it(session: Any) -> None:  # noqa: F811
    user = await _user(session, "admin")
    pid = await _project(session, user)
    door = await _door(session, pid, user.id)
    svc, req, item = door["svc"], door["reqs"][4], door["items"][0]
    session.add(RequirementPositionLink(requirement_id=req.id, position_id=item.id, link_source="ai"))
    await session.flush()

    def codes(data: dict[str, Any]) -> list[str]:
        return next(x["boq_codes"] for x in data["lines"] if x["attribute"] == req.attribute)

    assert codes(await svc.release_sheet(pid, door["second"].id)) == []
    await svc.link_boq_item(pid, door["article"].id, req.id, item.id, user.id)
    assert codes(await svc.release_sheet(pid, door["second"].id)) == ["08.01"]


async def test_the_warning_appears_only_once_the_article_is_linked(session: Any) -> None:  # noqa: F811
    user = await _user(session, "admin")
    pid = await _project(session, user)
    door = await _door(session, pid, user.id)
    svc, article = door["svc"], door["article"]

    async def missing() -> int:
        view = await svc.article_view(pid, article.id)
        return sum(f["code"] == "requirement_without_position" for f in view["findings"])

    assert await missing() == 9
    for r, item in zip(door["reqs"][:3], door["items"], strict=True):
        await svc.unlink_boq_item(pid, article.id, r.id, item.id, user.id)
    assert await missing() == 0


async def test_links_stay_inside_the_project_and_need_the_edit_role(session: Any) -> None:  # noqa: F811
    owner = await _user(session, "admin")
    pid = await _project(session, owner)
    door = await _door(session, pid, owner.id)
    other = BOQ(project_id=await _project(session, owner), name="Other")
    session.add(other)
    await session.flush()
    foreign = Position(boq_id=other.id, ordinal="1", description="Foreign", unit="m")
    session.add(foreign)
    await session.flush()
    url = f"{PREFIX}/projects/{pid}/articles/{door['article'].id}/boq-links"
    body = {"requirement_id": str(door["reqs"][5].id), "position_id": str(door["items"][0].id)}
    async with _client(session, owner, "admin") as c:
        r = await c.post(url, json={**body, "position_id": str(foreign.id)})
        assert (r.status_code, r.json()["detail"]["code"]) == (404, "boq_item_not_found")
        r = await c.post(url, json=body)
        assert r.status_code == 201, r.text
        assert r.json()["boq_links"][body["requirement_id"]][0]["ordinal"] == "08.01"
        assert (await c.delete(f"{url}/{body['requirement_id']}/{body['position_id']}")).status_code == 204
    async with _client(session, owner, "viewer") as c:
        assert (await c.post(url, json=body)).status_code == 403
    stranger = await _user(session)
    async with _client(session, stranger, "editor") as c:
        r = await c.get(f"{PREFIX}/projects/{pid}/releases/{door['second'].id}/sheet.pdf")
        assert r.status_code == 404
    unconfirmed = (
        (await session.execute(select(Target).where(Target.confirmed_by.is_(None), Target.project_id == pid)))
        .scalars()
        .all()
    )
    assert len(unconfirmed) == 2


@pytest.mark.parametrize("locale", ["de", "ar", "zh", "th", "bn"])
async def test_the_sheet_prints_in_scripts_the_latin_face_lacks(session: Any, locale: str) -> None:  # noqa: F811
    user = await _user(session, "admin")
    pid = await _project(session, user)
    door = await _door(session, pid, user.id)
    from app.modules.requirement_spec.sheet import render_sheet

    data = await door["svc"].release_sheet(pid, door["second"].id)
    pdf = render_sheet({**data, "superseded_by": 3}, project_name="P", country="DE", locale=locale)
    assert _pages(pdf)
