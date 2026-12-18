# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""AI takeoff pipeline against real PostgreSQL: profile store, run, review, undo, tenant AI settings."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import pdf_reader
from app.modules.takeoff import ai_benchmark as bench
from app.modules.takeoff.ai_pipeline_service import AiPipelineService
from app.modules.takeoff.models import TakeoffDocument
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session() as s:
        yield s


async def _project(session: AsyncSession) -> tuple[uuid.UUID, str]:
    from app.modules.projects.models import Project
    from app.modules.users.models import User

    owner = User(id=uuid.uuid4(), email=f"o-{uuid.uuid4().hex[:6]}@test.io", hashed_password="x", full_name="Owner")
    session.add(owner)
    await session.flush()
    proj = Project(id=uuid.uuid4(), name="AI takeoff", owner_id=owner.id)
    session.add(proj)
    await session.flush()
    return proj.id, str(owner.id)


async def test_profile_override_export_import_and_reset(session: AsyncSession) -> None:
    svc = AiPipelineService(session)
    keys = [p["key"] for p in await svc.list_profiles()]
    assert {"building", "landscape"} <= set(keys)

    custom = {"key": "landscape", "name": "Landscape (firm)", "trade": "landscape", "min_confidence": 0.8,
              "classes": [{"key": "lawn", "label": "Lawn", "geometry": "area", "synonyms": ["turf"]}]}  # fmt: skip
    prof, errors = await svc.save_profile(custom, user_id="u1")
    assert errors == [] and prof is not None
    got = await svc.get_profile("landscape")
    assert got is not None and got.min_confidence == 0.8 and [c.key for c in got.classes] == ["lawn"]
    assert next(p for p in await svc.list_profiles() if p["key"] == "landscape")["origin"] == "custom"

    exported = await svc.export_profiles()
    assert {"building", "landscape"} <= {p["key"] for p in exported["profiles"]}
    result = await svc.import_profiles({**exported, "profiles": [*exported["profiles"], {"key": "BAD"}]}, user_id="u1")
    assert "BAD" in result["rejected"] and "landscape" in result["imported"]

    assert await svc.delete_profile("landscape") is True
    reset = await svc.get_profile("landscape")
    assert reset is not None and len(reset.classes) == 8  # the built-in is back as shipped


async def test_run_review_accept_and_undo_on_real_tables(session: AsyncSession) -> None:
    project_id, user_id = await _project(session)
    doc = TakeoffDocument(filename="plan.pdf", pages=1, size_bytes=1, content_type="application/pdf",
                          owner_id=user_id, project_id=str(project_id))  # fmt: skip
    session.add(doc)
    await session.flush()

    spec = bench.landscape_good()
    pdf = pdf_reader.open_pdf(bench.render_vector_pdf(spec))
    drawings, words = pdf[0].drawings(), pdf[0].words()
    pdf.close()

    svc = AiPipelineService(session)
    run = await svc.start_run(project_id=project_id, document_id=str(doc.id), page=1, profile_key="landscape",
                              scale_pixels_per_unit=spec.scale, user_id=user_id)  # fmt: skip
    await svc.execute_run(
        run.id,
        user_id=user_id,
        pdf_loader=lambda _d, _p: {"drawings": drawings, "words": words, "page_w": spec.width, "page_h": spec.height},
    )
    run = await svc.get_run(run.id)
    assert run.status == "review" and run.proposal_count == 8
    assert run.metadata_["quality"]["class"] == "good"

    rows = await svc.run_rows(run.id)
    assert {r.review_status for r in rows} == {"proposed"}
    assert await svc.measurement_repo.count_unreviewed_for_project(project_id) == 8

    renamed = await svc.edit_candidate(run.id, rows[0].id, class_key=None, annotation="renamed")
    assert renamed["id"] == str(rows[0].id)

    out = await svc.accept(run.id, measurement_ids=None, min_confidence=0.85, acknowledge_unsure=False)
    assert out["confirmed"] == 8
    assert await svc.measurement_repo.count_confirmed_for_project(project_id) == 8
    assert await svc.measurement_repo.count_unsure_confirmed_for_project(project_id) == 0

    undone = await svc.undo_run(run.id)
    assert undone == {"undone": 8, "kept_linked": 0}
    assert (await svc.get_run(run.id)).status == "undone"
    assert await svc.measurement_repo.count_confirmed_for_project(project_id) == 0


async def test_a_rerun_replaces_open_proposals_and_keeps_accepted(session: AsyncSession) -> None:
    project_id, user_id = await _project(session)
    doc = TakeoffDocument(filename="plan.pdf", pages=1, size_bytes=1, content_type="application/pdf",
                          owner_id=user_id, project_id=str(project_id))  # fmt: skip
    session.add(doc)
    await session.flush()
    spec = bench.landscape_good()
    pdf = pdf_reader.open_pdf(bench.render_vector_pdf(spec))
    drawings, words = pdf[0].drawings(), pdf[0].words()
    pdf.close()
    page = {"drawings": drawings, "words": words, "page_w": spec.width, "page_h": spec.height}
    svc = AiPipelineService(session)

    async def _run() -> uuid.UUID:
        run = await svc.start_run(project_id=project_id, document_id=str(doc.id), page=1, profile_key="landscape",
                                  scale_pixels_per_unit=spec.scale, user_id=user_id)  # fmt: skip
        await svc.execute_run(run.id, user_id=user_id, pdf_loader=lambda _d, _p: page)
        return run.id

    first = await _run()
    rows = await svc.run_rows(first)
    await svc.accept(first, measurement_ids=[str(rows[0].id)], min_confidence=None, acknowledge_unsure=True)
    await _run()
    await _run()
    open_rows = await svc.measurement_repo.list_proposals_for_document(str(doc.id), page=1)
    assert len(open_rows) == 8  # one run's worth, not three
    assert await svc.measurement_repo.count_confirmed_for_project(project_id) == 1


async def test_tenant_ai_settings_round_trip_and_key_is_encrypted(session: AsyncSession, monkeypatch) -> None:
    from app.modules.ai import tenant_settings as ts

    # The machine running the tests may carry provider keys in its environment; this test is about the rows.
    def _no_user_provider(_settings, **_kw):  # noqa: ANN001, ANN202
        raise ValueError("no key")

    monkeypatch.setattr(ts, "resolve_provider_key_model", _no_user_provider)

    assert ts.tenant_view(await ts.get_tenant_row(session))["configured"] is False
    row = await ts.save_tenant_settings(
        session, user_id="admin", provider="azure_openai", model="dep1", api_key="sk-secret-azure",
        azure_endpoint="https://acme.openai.azure.com/", azure_api_version="2024-10-21", cost_cap_usd=3.0,
    )  # fmt: skip
    assert row.api_key and "sk-secret-azure" not in row.api_key
    view = ts.tenant_view(await ts.get_tenant_row(session))
    assert view["configured"] is True and view["azure_endpoint"] == "https://acme.openai.azure.com"
    assert "sk-secret-azure" not in str(view)

    # None keeps the stored key; '' clears it.
    await ts.save_tenant_settings(session, user_id="admin", provider="azure_openai", model="dep2", api_key=None,
                                  azure_endpoint="https://acme.openai.azure.com", azure_api_version="", cost_cap_usd=None)  # fmt: skip
    assert (await ts.get_tenant_row(session)).api_key
    await ts.save_tenant_settings(session, user_id="admin", provider="openai", model="gpt-4.1", api_key="",
                                  azure_endpoint="", azure_api_version="", cost_cap_usd=None)  # fmt: skip
    assert (await ts.get_tenant_row(session)).api_key is None
    assert ts._tenant_resolved(await ts.get_tenant_row(session)) is None

    # A user with no key of their own gets the instance default; none configured is a clear error.
    uid = str(uuid.uuid4())
    with pytest.raises(ts.AINotConfiguredError):
        await ts.resolve_for_user(session, uid)
    await ts.save_tenant_settings(session, user_id="admin", provider="openai", model="gpt-4.1", api_key="tk",
                                  azure_endpoint="", azure_api_version="", cost_cap_usd=None)  # fmt: skip
    resolved = await ts.resolve_for_user(session, uid)
    assert (resolved.provider, resolved.source, resolved.api_key) == ("openai", "tenant", "tk")
