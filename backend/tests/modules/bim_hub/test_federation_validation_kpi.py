# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Federation validation rules and coordination KPIs."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.validation.engine import ValidationEngine, rule_registry
from app.modules.bi_dashboards import kpis
from app.modules.bim_hub.federation_validators import (
    FEDERATION_RULE_SET,
    register_federation_rules,
)
from app.modules.bim_hub.models import BIMFederation, BIMFederationModel, BIMModel
from tests._pg import transactional_session


async def _run(members: list[dict], **meta) -> dict[str, list]:
    register_federation_rules()
    register_federation_rules()  # idempotent
    report = await ValidationEngine(rule_registry).validate({"members": members}, [FEDERATION_RULE_SET], metadata=meta)
    out: dict[str, list] = {}
    for r in report.results:
        out.setdefault(r.rule_id, []).append(r)
    return out


@pytest.mark.asyncio
async def test_empty_federation_is_flagged() -> None:
    res = await _run([])
    assert [r.passed for r in res["federation.has_models"]] == [False]


@pytest.mark.asyncio
async def test_misaligned_member_is_flagged_and_clean_one_passes() -> None:
    res = await _run(
        [
            {"bim_model_id": "a", "model_name": "Arch", "alignment_flags": []},
            {"bim_model_id": "b", "model_name": "MEP", "alignment_flags": ["far_from_origin"]},
        ]
    )
    rows = {r.element_ref: r for r in res["federation.members_aligned"]}
    assert rows["a"].passed and not rows["b"].passed
    assert rows["b"].details["flags"] == ["far_from_origin"]
    assert res["federation.has_models"][0].passed


@pytest.mark.asyncio
async def test_stale_pin_only_after_the_allowed_days() -> None:
    now = datetime(2026, 12, 1, tzinfo=UTC)

    def member(days: int) -> dict:
        return {
            "bim_model_id": f"m{days}",
            "model_name": "M",
            "update_notice": {"detected_at": (now - timedelta(days=days)).isoformat(), "revision_code": "C03"},
        }

    res = await _run([member(3), member(30), {"bim_model_id": "none", "update_notice": None}], now=now)
    rows = {r.element_ref: r for r in res["federation.no_stale_pin"]}
    assert rows["m3"].passed and rows["none"].passed
    assert not rows["m30"].passed and rows["m30"].details["days"] == 30
    tight = await _run([member(3)], now=now, stale_pin_days=1)
    assert not tight["federation.no_stale_pin"][0].passed


@pytest.mark.asyncio
async def test_kpis_are_registered_and_count_pending_updates() -> None:
    assert "federations_updates_pending" in kpis.KPI_FORMULAS
    assert "federation_open_issues" in kpis.KPI_FORMULAS
    async with transactional_session() as s:
        from app.modules.projects.models import Project
        from app.modules.users.models import User

        owner = User(id=uuid.uuid4(), email=f"o-{uuid.uuid4().hex[:6]}@test.io", hashed_password="x", full_name="O")
        s.add(owner)
        await s.flush()
        project = Project(id=uuid.uuid4(), name="P", owner_id=owner.id, currency="EUR")
        s.add(project)
        await s.flush()
        feds = []
        for notice in ({"revision_code": "C02"}, None):
            fed = BIMFederation(id=uuid.uuid4(), project_id=project.id, name="F")
            model = BIMModel(
                id=uuid.uuid4(), project_id=project.id, name="M", discipline="arch", version="1", status="ready"
            )
            s.add_all([fed, model])
            await s.flush()
            s.add(
                BIMFederationModel(federation_id=fed.id, bim_model_id=model.id, discipline="arch", update_notice=notice)
            )
            feds.append(fed)
        await s.commit()

        res = await kpis.federations_updates_pending_kpi(s, project_id=project.id)
        assert int(res.value) == 1
        assert res.breakdown == {"federations": 2, "with_updates": 1}

        from app.modules.bcf.models import BCFTopic

        def topic(status: str, fed_id: uuid.UUID | None) -> BCFTopic:
            return BCFTopic(
                id=uuid.uuid4(),
                project_id=project.id,
                guid=str(uuid.uuid4()),
                title="T",
                topic_status=status,
                metadata_={"federation_context": {"federation_id": str(fed_id)}} if fed_id else {},
            )

        s.add_all(
            [topic("Open", feds[0].id), topic("Open", feds[0].id), topic("Closed", feds[0].id), topic("Open", None)]
        )
        await s.commit()
        issues = await kpis.federation_open_issues_kpi(s, project_id=project.id)
        assert int(issues.value) == 2
        assert issues.breakdown["by_federation"] == {str(feds[0].id): 2}
        # an unrelated project sees nothing
        assert int((await kpis.federation_open_issues_kpi(s, project_id=uuid.uuid4())).value) == 0
