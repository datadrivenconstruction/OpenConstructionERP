"""Site notice rule set: each rule passes and fails, and the service gates issue and close on it."""

from __future__ import annotations

import uuid
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.validation.engine import ValidationContext
from app.modules.site_notices.validators import (
    NoticeClosureEvidenceRule,
    NoticeClosureVerifiedRule,
    NoticeHasRemarksRule,
    NoticeNotOverdueRule,
    NoticePresetFieldsRule,
    register_site_notice_validation_rules,
)


def _remark(**kw: object) -> dict:
    base = {
        "ordinal": 1,
        "status": "verified",
        "due_date": "2026-11-20",
        "description": "Rebar cover below 25 mm",
        "norm_ref": "SP 63.13330 10.3",
        "required_action": "Repair",
        "evidence_count": 1,
    }
    base.update(kw)
    return base


def _notice(remarks: list | None = None, **kw: object) -> dict:
    base = {
        "id": "s1",
        "status": "closed",
        "preset": "RU",
        "kind": "site_instruction",
        "require_photo_evidence": True,
        "verified_by": "inspector",
        "remarks": [_remark()] if remarks is None else remarks,
    }
    base.update(kw)
    return {"notice": base}


async def _run(rule: object, data: dict) -> list:
    return await rule.validate(ValidationContext(data=data, metadata={"locale": "en", "today": "2026-12-01"}))


CASES = [
    (NoticeHasRemarksRule, _notice(), _notice(remarks=[])),
    (NoticePresetFieldsRule, _notice(), _notice(remarks=[_remark(norm_ref=" ")])),
    (NoticeClosureEvidenceRule, _notice(), _notice(remarks=[_remark(evidence_count=0)])),
    (NoticeClosureVerifiedRule, _notice(), _notice(verified_by=None)),
    (
        NoticeNotOverdueRule,
        _notice(status="issued", remarks=[_remark(status="open", due_date="2026-12-05")]),
        _notice(status="issued", remarks=[_remark(status="open", due_date="2026-11-20")]),
    ),
]


@pytest.mark.parametrize(("rule_cls", "good", "bad"), CASES, ids=lambda v: getattr(v, "__name__", ""))
async def test_rule_passes_and_fails(rule_cls: type, good: dict, bad: dict) -> None:
    rule = rule_cls()
    assert all(r.passed for r in await _run(rule, good))
    assert [r for r in await _run(rule, bad) if not r.passed]


def _stored(**remark: object) -> SimpleNamespace:
    r = {
        "ordinal": 1,
        "status": "open",
        "due_date": date(2020, 1, 1),
        "description": "Gap at the fire door",
        "location": "L2",
        "norm_ref": "",
        "required_action": "Seal",
        "evidence": [],
    }
    r.update(remark)
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        status="draft",
        preset="RU",
        kind="site_instruction",
        require_photo_evidence=True,
        verified_by=None,
        remarks=[SimpleNamespace(**r)],
    )


async def test_service_blocks_on_errors_and_keeps_warnings() -> None:
    from app.modules.site_notices.service import SiteNoticeService

    register_site_notice_validation_rules()
    svc = SiteNoticeService(None)  # type: ignore[arg-type]

    missing_norm = _stored()
    with pytest.raises(HTTPException) as exc:
        await svc.check_rules(missing_norm, "issued", "issued")
    assert exc.value.status_code == 422

    late = _stored(norm_ref="SP 63.13330 10.3")
    await svc.check_rules(late, "issued", "issued")
    assert any(w.get("rule_id") == "site_notices.not_overdue" for w in late.validation_warnings)


async def test_issue_falls_back_to_pdf_only_without_python_docx(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.site_notices import service as svc_mod

    stored: list[str] = []

    class Fake(svc_mod.SiteNoticeService):
        def issue_problems(self, notice):  # noqa: ANN001, ANN202
            return []

        async def check_rules(self, notice, operation, as_status):  # noqa: ANN001, ANN202
            return None

        async def _next_number(self, notice):  # noqa: ANN001, ANN202
            return "SI-0001", 1

        async def render(self, notice, fmt, countries=None):  # noqa: ANN001, ANN202
            if fmt == "docx":
                raise ImportError("docx")
            return b"%PDF-1.7", "n.pdf"

        async def _store_document(self, notice, data, filename, user_id):  # noqa: ANN001, ANN202
            stored.append(filename)
            return SimpleNamespace(id=uuid.uuid4(), file_path=None)

        async def _link(self, *a):  # noqa: ANN002, ANN202
            stored.append(a[2])

        async def _file_in_cde(self, *a):  # noqa: ANN002, ANN202
            return None

        async def _send_transmittal(self, *a):  # noqa: ANN002, ANN202
            return None

        async def _notify(self, *a):  # noqa: ANN002, ANN202
            return None

    class Session:
        async def flush(self) -> None:
            return None

        info: dict = {}

    monkeypatch.setattr(svc_mod, "publish_after_commit", lambda *a, **k: None)
    notice = _stored(norm_ref="x")
    notice.recipient_user_ids = []
    notice.recipient_name = "Builder Ltd"
    out = await Fake(Session()).issue(notice, str(uuid.uuid4()))  # type: ignore[arg-type]
    assert out.status == "issued" and out.docx_document_id is None and out.document_id is not None
    assert stored == ["n.pdf", "issued_as"]
