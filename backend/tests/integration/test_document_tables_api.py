# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document tables - the round trip end to end through the API.

1. A ruled table in an uploaded PDF is found, its numbers read with the
   column's own decimal mark.
2. Export stores the schedule workbook as a document (file version 1) and
   links the source PDF to it through file_references.
3. The schedule downloaded unchanged diffs empty; edited, the diff names the
   changed cell, the removed row and the added row, and confirming stores
   file version 2 of the same schedule document.
4. Rows of the table go into a BOQ through a column mapping saved as a template.
5. Model quantities become one table per category.
6. Another tenant sees none of it.
"""

from __future__ import annotations

import io
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

_BASE = "/api/v1/document-tables"


@pytest_asyncio.fixture(scope="module")
async def app_instance():
    from app.config import get_settings

    get_settings.cache_clear()

    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        from app.database import Base, engine
        from app.modules.document_tables import models as _dt  # noqa: F401
        from app.modules.projects import models as _proj  # noqa: F401

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield app


@pytest_asyncio.fixture(scope="module")
async def http_client(app_instance):
    async with AsyncClient(transport=ASGITransport(app=app_instance), base_url="http://test") as ac:
        yield ac


async def _user(client: AsyncClient, tag: str, role: str) -> tuple[str, dict[str, str]]:
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.users.models import User

    email = f"{tag}-{uuid.uuid4().hex[:8]}@doctables.io"
    password = f"Tbl{uuid.uuid4().hex[:6]}9"
    reg = await client.post(
        "/api/v1/users/auth/register", json={"email": email, "password": password, "full_name": f"User {tag}"}
    )
    assert reg.status_code in (200, 201), reg.text
    async with async_session_factory() as s:
        await s.execute(update(User).where(User.email == email.lower()).values(role=role, is_active=True))
        await s.commit()
    login = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return reg.json()["id"], {"Authorization": f"Bearer {login.json()['access_token']}"}


def _schedule_pdf() -> bytes:
    """One page with a ruled door schedule, rates printed with comma decimals."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

    data = [
        ["Pos.", "Description", "Unit", "Qty", "Rate"],
        ["01.01", "Door D1 900x2100", "pcs", "12", "1.250,00"],
        ["01.02", "Door D2 1000x2100", "pcs", "4", "1.480,50"],
        ["01.03", "Frame", "m", "18", "45,50"],
    ]
    buf = io.BytesIO()
    table = Table(data)
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
    SimpleDocTemplate(buf, pagesize=A4).build([table])
    return buf.getvalue()


async def _seed(owner_id: str) -> dict[str, str]:
    from app.database import async_session_factory
    from app.modules.bim_hub.models import BIMElement, BIMModel
    from app.modules.boq.models import BOQ
    from app.modules.projects.models import Project
    from app.modules.requirements.models import RequirementSet

    async with async_session_factory() as s:
        project = Project(id=uuid.uuid4(), name="Tower", description="", owner_id=uuid.UUID(owner_id))
        s.add(project)
        await s.flush()
        boq = BOQ(project_id=project.id, name="Doors")
        model = BIMModel(project_id=project.id, name="Tower ARC", status="ready")
        req_set = RequirementSet(project_id=project.id, name="Door specs")
        s.add_all([boq, model, req_set])
        await s.flush()
        elements = [
            ("IfcWall", "Wall 240", {"NetArea": 10.5, "NetVolume": 2.52}),
            ("IfcWall", "Wall 240", {"NetArea": 4.5, "NetVolume": 1.08}),
            ("IfcWall", "Wall 115", {"NetArea": 3, "flag": True}),
            ("IfcDoor", "D1", {"Count": 1}),
        ]
        for n, (cat, name, qty) in enumerate(elements):
            s.add(BIMElement(model_id=model.id, stable_id=f"e{n}", element_type=cat, name=name, quantities=qty))
        await s.commit()
        return {"project": str(project.id), "boq": str(boq.id), "model": str(model.id), "req_set": str(req_set.id)}


def _edit_workbook(content: bytes) -> bytes:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(content))
    ws = wb[[n for n in wb.sheetnames if n != "_meta"][0]]
    header = next(c.row for row in ws.iter_rows() for c in row if c.value == "_row")
    ws.cell(row=header + 1, column=4, value=14)  # 01.01 Qty 12 -> 14
    ws.delete_rows(header + 3)  # drop 01.03
    ws.cell(row=header + 3, column=1, value="01.04")
    ws.cell(row=header + 3, column=2, value="Threshold oak")
    ws.cell(row=header + 3, column=3, value="m")
    ws.cell(row=header + 3, column=4, value=6)
    ws.cell(row=header + 3, column=5, value=12.5)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _xlsx(content: bytes) -> dict:
    return {"file": ("schedule.xlsx", content, "application/octet-stream")}


@pytest.mark.asyncio
async def test_round_trip(http_client: AsyncClient) -> None:
    from sqlalchemy import select

    from app.database import async_session_factory
    from app.modules.boq.models import Position
    from app.modules.file_references.models import FileReference

    owner_id, auth = await _user(http_client, "owner", "editor")
    _, foreign = await _user(http_client, "foreign", "editor")
    ids = await _seed(owner_id)

    up = await http_client.post(
        "/api/v1/documents/upload/",
        params={"project_id": ids["project"], "category": "specification"},
        files={"file": ("door-schedule.pdf", _schedule_pdf(), "application/pdf")},
        headers=auth,
    )
    assert up.status_code == 201, up.text
    pdf_id = up.json()["id"]

    # 1. Extraction.
    ext = await http_client.post(f"{_BASE}/documents/{pdf_id}/extract/", json={}, headers=auth)
    assert ext.status_code == 201, ext.text
    tset = ext.json()
    assert len(tset["tables"]) == 1
    table = tset["tables"][0]
    assert table["page"] == 1
    assert [c["header"] for c in table["columns"]] == ["Pos.", "Description", "Unit", "Qty", "Rate"]
    assert [c["kind"] for c in table["columns"]] == ["text", "text", "unit", "number", "number"]
    assert table["rows"][1]["cells"] == ["01.02", "Door D2 1000x2100", "pcs", "4", "1480.5"]

    # Another tenant can neither read nor extract.
    assert (await http_client.get(f"{_BASE}/sets/{tset['id']}", headers=foreign)).status_code in (403, 404)
    foreign_extract = await http_client.post(f"{_BASE}/documents/{pdf_id}/extract/", json={}, headers=foreign)
    assert foreign_extract.status_code in (403, 404)

    # 2. Export -> schedule document v1, linked from the source PDF.
    exp = await http_client.post(f"{_BASE}/sets/{tset['id']}/export/", json={"table_indices": [0]}, headers=auth)
    assert exp.status_code == 200, exp.text
    schedule_id = exp.json()["schedule_document_id"]
    assert exp.json()["schedule_version"] == 1
    async with async_session_factory() as s:
        link = (await s.execute(select(FileReference).where(FileReference.file_id == pdf_id))).scalar_one()
    assert (link.target_type, link.target_id, link.relation) == ("document", schedule_id, "tables_exported_to")

    dl = await http_client.get(f"/api/v1/documents/{schedule_id}/download", headers=auth)
    assert dl.status_code == 200, dl.text
    original = dl.content

    # 3a. The unchanged workbook diffs empty and is not stored as a version.
    d0 = await http_client.post(f"{_BASE}/sets/{tset['id']}/diff/", files=_xlsx(original), headers=auth)
    assert d0.status_code == 200, d0.text
    assert d0.json()["empty"] is True, d0.json()
    v0 = await http_client.post(f"{_BASE}/sets/{tset['id']}/versions/", files=_xlsx(original), headers=auth)
    assert v0.status_code == 422

    # 3b. The edited workbook: diff, then confirm as version 2.
    edited = _edit_workbook(original)
    d1 = await http_client.post(f"{_BASE}/sets/{tset['id']}/diff/", files=_xlsx(edited), headers=auth)
    assert d1.status_code == 200, d1.text
    t0 = d1.json()["tables"][0]
    assert t0["rows_changed"] == [{"id": "r1", "changes": [{"column": "Qty", "old": "12", "new": "14"}]}]
    assert [r["id"] for r in t0["rows_removed"]] == ["r3"]
    assert t0["rows_added"][0]["cells"]["Description"] == "Threshold oak"

    v1 = await http_client.post(
        f"{_BASE}/sets/{tset['id']}/versions/", files=_xlsx(edited), data={"notes": "qty update"}, headers=auth
    )
    assert v1.status_code == 201, v1.text
    assert v1.json()["schedule_document_id"] == schedule_id
    assert v1.json()["schedule_version"] == 2
    chain = await http_client.get(
        "/api/v1/file-versions/", params={"file_id": schedule_id, "kind": "document"}, headers=auth
    )
    assert chain.status_code == 200, chain.text
    assert sorted(v["version_number"] for v in chain.json()) == [1, 2]
    # The next diff starts from version 2, so the same workbook is now unchanged.
    d2 = await http_client.post(f"{_BASE}/sets/{tset['id']}/diff/", files=_xlsx(edited), headers=auth)
    assert d2.json()["empty"] is True, d2.json()

    # 4. Push into the BOQ, saving the mapping.
    mapping = {"ordinal": "Pos.", "description": "Description", "unit": "Unit", "quantity": "Qty", "unit_rate": "Rate"}
    push = await http_client.post(
        f"{_BASE}/sets/{tset['id']}/push/",
        json={
            "table_index": 0,
            "target": "boq",
            "target_id": ids["boq"],
            "column_map": mapping,
            "save_template_as": "Door schedule",
        },
        headers=auth,
    )
    assert push.status_code == 200, push.text
    assert push.json()["created"] == 3
    assert push.json()["template_id"]
    async with async_session_factory() as s:
        stmt = select(Position).where(Position.boq_id == uuid.UUID(ids["boq"]))
        by_ordinal = {p.ordinal: p for p in (await s.execute(stmt)).scalars().all()}
    assert set(by_ordinal) == {"01.01", "01.02", "01.04"}
    assert float(by_ordinal["01.01"].quantity) == 14
    assert float(by_ordinal["01.02"].unit_rate) == 1480.5

    templates = await http_client.get(f"{_BASE}/mappings/", params={"project_id": ids["project"]}, headers=auth)
    assert [t["name"] for t in templates.json()["items"]] == ["Door schedule"]
    assert templates.json()["items"][0]["column_map"] == mapping

    # 4b. The same table into a requirement set and into a new draft requisition.
    from app.modules.procurement.models import MaterialRequisitionItem
    from app.modules.requirements.models import Requirement

    req_map = {"entity": "Description", "attribute": "Pos.", "constraint_value": "Qty", "unit": "Unit"}
    pushed = await http_client.post(
        f"{_BASE}/sets/{tset['id']}/push/",
        json={"table_index": 0, "target": "requirements", "target_id": ids["req_set"], "column_map": req_map},
        headers=auth,
    )
    assert pushed.status_code == 200, pushed.text
    assert pushed.json()["created"] == 3
    proc_map = {"description": "Description", "unit": "Unit", "quantity": "Qty", "unit_rate": "Rate"}
    proc = await http_client.post(
        f"{_BASE}/sets/{tset['id']}/push/",
        json={"table_index": 0, "target": "procurement", "column_map": proc_map, "save_template_as": "Doors MR"},
        headers=auth,
    )
    assert proc.status_code == 200, proc.text
    assert proc.json()["created"] == 3 and proc.json()["target_id"]
    async with async_session_factory() as s:
        reqs = (
            (await s.execute(select(Requirement).where(Requirement.requirement_set_id == uuid.UUID(ids["req_set"]))))
            .scalars()
            .all()
        )
        lines = (
            (
                await s.execute(
                    select(MaterialRequisitionItem).where(
                        MaterialRequisitionItem.requisition_id == uuid.UUID(proc.json()["target_id"])
                    )
                )
            )
            .scalars()
            .all()
        )
    assert sorted(r.attribute for r in reqs) == ["01.01", "01.02", "01.04"]
    by_desc = {line.description: line for line in lines}
    assert float(by_desc["Threshold oak"].quantity_requested) == 6
    assert float(by_desc["Threshold oak"].unit_cost) == 12.5
    procurement_templates = await http_client.get(
        f"{_BASE}/mappings/", params={"project_id": ids["project"], "target": "procurement"}, headers=auth
    )
    assert [t["name"] for t in procurement_templates.json()["items"]] == ["Doors MR"]

    # 5. Model quantities, one table per category.
    body = {"project_id": ids["project"], "model_id": ids["model"]}
    bim = await http_client.post(f"{_BASE}/bim-schedules/", json=body, headers=auth)
    assert bim.status_code == 201, bim.text
    walls = next(t for t in bim.json()["tables"] if t["title"] == "IfcWall")
    headers = [c["header"] for c in walls["columns"]]
    assert headers[:2] == ["Name", "Count"]
    assert "NetArea [m2]" in headers and "NetVolume [m3]" in headers
    row = next(r for r in walls["rows"] if r["cells"][0] == "Wall 240")
    assert row["cells"][1] == "2"
    assert row["cells"][headers.index("NetArea [m2]")] == "15"
    assert (await http_client.post(f"{_BASE}/bim-schedules/", json=body, headers=foreign)).status_code in (403, 404)
