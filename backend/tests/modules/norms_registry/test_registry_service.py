# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Norms registry against PostgreSQL: full-text ranking per language, clause-number lookup,
project applicability, superseded detection, imports, licence enforcement and presets."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import app.modules.projects.models  # noqa: F401
from app.modules.norms_registry.models import NormClause
from app.modules.norms_registry.schemas import (
    ApplicabilityIn,
    ClauseIn,
    DocumentIn,
    DocumentUpdate,
    DraftReview,
    LinkIn,
    PackIn,
    SelectionIn,
)
from app.modules.norms_registry.search import MARK_START, reset_trgm_probe
from app.modules.norms_registry.service import NormsError, NormsRegistryService, superseded_reference_count
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

USER = str(uuid.uuid4())


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    reset_trgm_probe()
    async with transactional_session(disable_fks=True) as s:
        yield s
    reset_trgm_probe()


async def _project(session: AsyncSession, status: str = "active") -> uuid.UUID:
    user = User(email=f"u{uuid.uuid4().hex[:8]}@norms.test", hashed_password="x")
    session.add(user)
    await session.flush()
    project = Project(name="Tower", owner_id=user.id, status=status)
    session.add(project)
    await session.flush()
    return project.id


def _doc(**kw) -> DocumentIn:  # type: ignore[no-untyped-def]
    base = {"country": "DE", "code": "DIN TEST", "title": "Test", "language": "de", "licence_mode": "full_text"}
    base.update(kw)
    return DocumentIn.model_validate(base)


async def _seed(svc: NormsRegistryService) -> None:
    await svc.import_pack(
        PackIn(
            documents=[
                _doc(
                    code="DIN 1045",
                    clauses=[
                        ClauseIn(number="5", title="Bewehrung", text="Allgemeine Regeln für Stahl."),
                        ClauseIn(number="5.2", title="Mindestbewehrung", text="Die Bewehrung der Wände ist zu prüfen."),
                        ClauseIn(number="5.2.1", title="Wände", text="Wände mit Öffnungen."),
                        ClauseIn(number="6", title="Beton", text="Die Betondeckung beträgt 30 mm."),
                    ],
                ),
                _doc(
                    country="RU",
                    language="ru",
                    code="СП 63.13330.2018",
                    title="Бетонные и железобетонные конструкции",
                    clauses=[
                        ClauseIn(number="10.3", title="Армирование", text="Требования к армированию плит и стен."),
                        ClauseIn(number="10.4", title="Защитный слой", text="Толщина защитного слоя бетона."),
                    ],
                ),
                _doc(
                    country="KZ",
                    language="kk",
                    code="ҚР ҚН 1",
                    title="Құрылыс",
                    clauses=[ClauseIn(number="1", title="Арматура", text="Арматураны тексеру қажет.")],
                ),
            ]
        ),
        USER,
    )


@pytest.mark.asyncio
async def test_fulltext_german_russian_and_simple_fallback(session: AsyncSession) -> None:
    svc = NormsRegistryService(session)
    await _seed(svc)

    # German stemming: an inflected query finds the stem, the clause titled with it ranks first
    de = await svc.search("Bewehrungen")
    assert de.items and de.items[0].number in {"5", "5.2"}
    assert {h.number for h in de.items} >= {"5", "5.2"}
    assert MARK_START in de.items[0].highlight

    # accent folding: "Wande" finds "Wände"
    folded = await svc.search("Wande")
    assert "5.2.1" in {h.number for h in folded.items}

    # Cyrillic with Russian stemming: "армированию" vs query "армирование"
    ru = await svc.search("армирование")
    assert ru.items and ru.items[0].number == "10.3"
    assert ru.items[0].citation.startswith("СП 63.13330.2018")

    # no stemmer for Kazakh: the simple configuration still matches the exact word
    kk = await svc.search("Арматураны")
    assert [h.country for h in kk.items] == ["KZ"]

    # filters
    only_ru = await svc.search("бетона", country="RU")
    assert only_ru.items and {h.country for h in only_ru.items} == {"RU"}


@pytest.mark.asyncio
async def test_clause_number_lookup(session: AsyncSession) -> None:
    svc = NormsRegistryService(session)
    await _seed(svc)

    exact = await svc.search("5.2")
    assert exact.items[0].number == "5.2" and exact.items[0].match == "number"
    assert exact.items[1].number == "5.2.1" and exact.items[1].match == "number_child"

    scoped = await svc.search("СП 63.13330.2018 10.4")
    assert [h.number for h in scoped.items][:1] == ["10.4"]

    # a typed trailing dot is normalised away; pg_trgm (absent on the embedded cluster) is optional
    reset_trgm_probe()
    similar = await svc.search("5.2.1.")
    assert similar.items[0].number == "5.2.1"
    if similar.trigram:
        near = await svc.search("5.21")
        assert "5.2.1" in {h.number for h in near.items}


@pytest.mark.asyncio
async def test_applicability_resolves_country_documents_and_exclusions(session: AsyncSession) -> None:
    svc = NormsRegistryService(session)
    await _seed(svc)
    project_id = await _project(session)
    extra = await svc.create_document(_doc(country="GB", language="en", code="BS 1", title="Extra"), USER)
    din = (await svc.list_documents(country="DE"))[0][0]

    out = await svc.set_applicability(
        project_id,
        ApplicabilityIn(
            selections=[
                SelectionIn(kind="country", country="RU"),
                SelectionIn(kind="document", document_id=extra.id),
                SelectionIn(kind="document", document_id=din.id, mode="exclude"),
            ]
        ),
        USER,
    )
    codes = {d.code for d in out.documents}
    assert codes == {"СП 63.13330.2018", "BS 1"}

    hits = await svc.search_norms(project_id, "Bewehrung", 10)
    assert hits.items == []
    hits = await svc.search_norms(project_id, "армирование", 10)
    assert hits.items and hits.items[0].country == "RU"


@pytest.mark.asyncio
async def test_superseded_norm_on_active_project_is_detected(session: AsyncSession) -> None:
    svc = NormsRegistryService(session)
    project_id = await _project(session)
    old = await svc.create_document(
        _doc(code="SP OLD", title="Old", clauses=[ClauseIn(number="5", title="Rule")]), USER
    )
    new = await svc.create_document(_doc(code="SP NEW", title="New"), USER)
    clause_id = (await session.execute(text("SELECT id FROM oe_norms_registry_clause LIMIT 1"))).scalar()
    await svc.create_link(
        LinkIn(clause_id=uuid.UUID(str(clause_id)), target_kind="ncr", target_id=uuid.uuid4(), project_id=project_id),
        USER,
    )
    await svc.set_applicability(
        project_id, ApplicabilityIn(selections=[SelectionIn(kind="document", document_id=old.id)]), USER
    )

    assert (await superseded_reference_count(session, project_id))[0] == 0
    await svc.update_document(old.id, DocumentUpdate(status="superseded", superseded_by_id=new.id), USER)

    count, breakdown = await superseded_reference_count(session, project_id)
    assert count == 2 and breakdown
    assert (await superseded_reference_count(session, None, set()))[0] == 0

    report = await svc.validate_project(project_id)
    rules = {f.rule_id for f in report.findings}
    assert {"norms_registry.superseded_selected", "norms_registry.superseded_reference"} <= rules
    assert report.status == "warnings"

    # current-only search hides the superseded edition
    assert (await svc.search("5", current_only=True)).items == []


@pytest.mark.asyncio
async def test_licence_is_enforced_on_import_and_downgrade(session: AsyncSession) -> None:
    svc = NormsRegistryService(session)
    result = await svc.import_pack(
        PackIn(
            documents=[
                _doc(
                    code="REF 1",
                    licence_mode="reference",
                    clauses=[ClauseIn(number="1", title="Scope", summary="S", text="Full text")],
                ),
                _doc(
                    code="SUM 1",
                    licence_mode="summary",
                    clauses=[ClauseIn(number="1", title="Scope", summary="S", text="Full text")],
                ),
                _doc(code="FULL 1", clauses=[ClauseIn(number="1", title="Scope", text="Full text")]),
            ]
        ),
        USER,
    )
    assert result.documents_created == 3 and result.clauses_created == 3
    rows = {
        code: (body, summary)
        for code, body, summary in (
            await session.execute(
                text(
                    "SELECT d.code, c.body, c.summary FROM oe_norms_registry_clause c "
                    "JOIN oe_norms_registry_document d ON d.id = c.document_id"
                )
            )
        ).all()
    }
    assert rows["REF 1"] == (None, None)
    assert rows["SUM 1"] == (None, "S")
    assert rows["FULL 1"][0] == "Full text"

    full_id = result.document_ids[2]
    await svc.update_document(full_id, DocumentUpdate(licence_mode="reference"), USER)
    body = (
        await session.execute(
            text("SELECT body FROM oe_norms_registry_clause WHERE document_id = :d"), {"d": str(full_id)}
        )
    ).scalar()
    assert body is None

    again = await svc.import_pack(PackIn(documents=[_doc(code="FULL 1")]), USER)
    assert again.documents_created == 0 and again.documents_skipped == 1


@pytest.mark.asyncio
async def test_csv_pack_and_file_draft_need_a_human(session: AsyncSession) -> None:
    svc = NormsRegistryService(session)
    csv_bytes = b"number,title,summary,text,discipline,tags\n1,Scope,,Applies,,a;b\n1.1,Terms,,Words,,\n"
    pack = svc.pack_from_csv(csv_bytes, _doc(code="CSV 1"))
    assert [c.number for c in pack.documents[0].clauses] == ["1", "1.1"]
    assert pack.documents[0].clauses[0].tags == ["a", "b"]
    await svc.import_pack(pack, USER)
    tree = await svc.clause_tree((await svc.list_documents(q="CSV 1"))[0][0].id)
    assert [(n.number, n.depth) for n in tree] == [("1", 1), ("1.1", 2)]
    assert tree[1].parent_id == tree[0].id

    txt = "1 Scope\nThis code applies to buildings.\n2 Fire safety\n2.1 Escape routes\nRoutes shall be kept free.\n"
    draft = await svc.create_draft_from_file(txt.encode(), "code.txt", _doc(code="TXT 1"), USER)
    assert draft.status == "pending" and 0 < draft.confidence <= 1
    assert [c["number"] for c in draft.payload["clauses"]] == ["1", "2", "2.1"]
    assert (await svc.list_documents(q="TXT 1"))[1] == 0

    reviewed = await svc.review_draft(draft.id, DraftReview(decision="accepted"), USER)
    assert reviewed.status == "accepted" and reviewed.applied_record_id
    assert (await svc.list_documents(q="TXT 1"))[1] == 1
    with pytest.raises(NormsError):
        await svc.review_draft(draft.id, DraftReview(decision="rejected"), USER)


@pytest.mark.asyncio
async def test_presets_install_shared_and_tenant_scope(session: AsyncSession) -> None:
    svc = NormsRegistryService(session)
    presets = {p.key: p for p in await svc.list_presets()}
    assert {"iso19650", "eurocodes", "de", "ru", "gb", "us"} <= set(presets)
    result = await svc.install_preset("ru", USER)
    assert result.documents_created > 0
    assert (await svc.list_presets())[0] is not None
    assert {p.key: p for p in await svc.list_presets()}["ru"].installed

    # a superseded edition in the preset is linked to its successor
    old = next(d for d in (await svc.list_documents(country="RU"))[0] if d.code == "СП 63.13330.2012")
    assert old.status == "superseded" and old.superseded_by_id is not None

    # tenant rows stay private, shared presets are visible to every tenant
    a = NormsRegistryService(session, "tenant-a")
    b = NormsRegistryService(session, "tenant-b")
    own = await a.create_document(_doc(code="PRIVATE 1"), USER)
    assert any(d.id == own.id for d in (await a.list_documents())[0])
    assert not any(d.id == own.id for d in (await b.list_documents())[0])
    assert (await b.list_documents(country="RU"))[1] > 0
    with pytest.raises(NormsError):
        await b.get_document(own.id)


@pytest.mark.asyncio
async def test_links_are_idempotent_and_carry_citations(session: AsyncSession) -> None:
    svc = NormsRegistryService(session)
    await _seed(svc)
    clause = (await session.execute(text("SELECT id FROM oe_norms_registry_clause WHERE number = '10.3'"))).scalar()
    target = uuid.uuid4()
    data = LinkIn(clause_id=uuid.UUID(str(clause)), target_kind="requirement", target_id=target)
    first = await svc.create_link(data, USER)
    second = await svc.create_link(data, USER)
    assert first.id == second.id
    assert "п. 10.3" in first.clause.citation
    assert first.clause.deep_link.startswith("/norms-registry?document=")
    listed = await svc.list_links(target_kind="requirement", target_id=target)
    assert [lk.id for lk in listed] == [first.id]
    await svc.delete_link(first.id, USER)
    assert await svc.list_links(target_kind="requirement", target_id=target) == []
    assert isinstance(await session.get(NormClause, uuid.UUID(str(clause))), NormClause)


@pytest.mark.asyncio
async def test_tenant_cannot_write_shared_documents(session: AsyncSession) -> None:
    shared = await NormsRegistryService(session).create_document(_doc(code="SHARED 1"), USER)
    assert shared.tenant_id is None
    tenant = NormsRegistryService(session, "tenant-a")
    with pytest.raises(NormsError) as exc:
        await tenant.update_document(shared.id, DocumentUpdate(title="Hijacked"), USER)
    assert exc.value.status == 403
    with pytest.raises(NormsError):
        await tenant.add_clause(shared.id, ClauseIn(number="9", title="Injected", text="x"))
    with pytest.raises(NormsError):
        await tenant.delete_document(shared.id)
    own = await tenant.create_document(_doc(code="OWN 1"), USER)
    assert (await tenant.update_document(own.id, DocumentUpdate(title="Mine"), USER)).title == "Mine"
    admin = NormsRegistryService(session, "tenant-a", is_admin=True)
    assert (await admin.update_document(shared.id, DocumentUpdate(title="Fixed"), USER)).title == "Fixed"
