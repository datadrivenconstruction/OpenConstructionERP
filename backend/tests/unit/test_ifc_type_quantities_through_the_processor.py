"""IFC type quantities and zero values, observed through ``process_ifc_file`` on a real STEP text."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.modules.bim_hub.ifc_processor import process_ifc_file

IFC = """ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');
FILE_NAME('t.ifc','2026-04-26',('T'),('OE'),'','OE','');
FILE_SCHEMA(('IFC4'));
ENDSEC;
DATA;
#1= IFCORGANIZATION($,'OE',$,$,$);
#2= IFCAPPLICATION(#1,'1.0','OE','OE');
#5= IFCOWNERHISTORY(#1,#2,$,.READWRITE.,$,$,$,0);
#10= IFCPROJECT('0001',#5,'P',$,$,$,$,$,$);
#40= IFCBUILDINGSTOREY('0004',#5,'EG',$,$,$,$,$,.ELEMENT.,0.0);
#50= IFCWALL('0010',#5,'Wall A',$,$,$,$,$,$);
#51= IFCWALL('0011',#5,'Wall B',$,$,$,$,$,$);
#60= IFCRELCONTAINEDINSPATIALSTRUCTURE('0020',#5,'F','C',(#50,#51),#40);
#70= IFCQUANTITYLENGTH('Length',$,$,4.0,$);
#71= IFCQUANTITYAREA('NetSideArea',$,$,10.0,$);
#72= IFCQUANTITYLENGTH('Length',$,$,6.0,$);
#73= IFCQUANTITYVOLUME('NetVolume',$,$,0.0,$);
#80= IFCELEMENTQUANTITY('0q1',#5,'Qto_WallBaseQuantities',$,$,(#70,#71,#73));
#81= IFCELEMENTQUANTITY('0q2',#5,'Qto_WallBaseQuantities',$,$,(#72));
#90= IFCWALLTYPE('0t',#5,'WT01',$,$,(#80),$,$,$,.STANDARD.);
#91= IFCRELDEFINESBYTYPE('0r1',#5,$,$,(#50,#51),#90);
#92= IFCRELDEFINESBYPROPERTIES('0r2',#5,$,$,(#50),#81);
ENDSEC;
END-ISO-10303-21;
"""


@pytest.fixture
def processed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    monkeypatch.setattr("app.modules.boq.cad_import.find_converter", lambda _ext: None)
    source = tmp_path / "t.ifc"
    source.write_text(IFC, encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    return process_ifc_file(source, out)


def test_the_type_supplies_quantities_and_the_element_overrides(processed: dict) -> None:
    by_name = {e["name"]: e["quantities"] for e in processed["elements"]}

    assert by_name["Wall A"] == {"Length": 6.0, "NetSideArea": 10.0}
    assert by_name["Wall B"] == {"Length": 4.0, "NetSideArea": 10.0}


def test_a_zero_quantity_is_reported_with_its_element(processed: dict) -> None:
    warnings = processed["quantity_warnings"]

    assert {(w["quantity"], w["reason"]) for w in warnings} == {("NetVolume", "zero")}


def test_the_warnings_reach_the_model_metadata(processed: dict) -> None:
    from app.modules.bim_hub.ifc_processor import quantity_warning_metadata

    meta = quantity_warning_metadata(processed)

    assert {w["quantity"] for w in meta["quantity_warnings"]} == {"NetVolume"}
    assert quantity_warning_metadata({"quantity_warnings": []}) == {}
    assert len(quantity_warning_metadata({"quantity_warnings": [{}] * 900})["quantity_warnings"]) == 500


@pytest.mark.asyncio
async def test_the_endpoint_returns_the_stored_warnings_of_an_existing_model(monkeypatch: pytest.MonkeyPatch) -> None:
    import uuid
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from app.modules.bim_hub import router
    from app.modules.bim_hub.schemas import CreateModelFromDocumentRequest
    from app.modules.documents import repository

    model = SimpleNamespace(
        id=uuid.uuid4(),
        name="house",
        model_format="ifc",
        status="ready",
        element_count=12,
        error_message=None,
        metadata_={"quantity_warnings": [{"quantity": "NetVolume", "reason": "zero", "set": "Qto_Wall"}]},
    )
    document = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        name="house.ifc",
        metadata_={"source_module": "bim_hub", "source_id": str(model.id)},
    )
    monkeypatch.setattr(repository.DocumentRepository, "get_by_id", AsyncMock(return_value=document))
    monkeypatch.setattr(router, "_verify_project_access", AsyncMock(return_value=None))
    service = SimpleNamespace(session=MagicMock(), get_model=AsyncMock(return_value=model))

    out = await router.create_model_from_document(
        CreateModelFromDocumentRequest(document_id=document.id),
        MagicMock(),
        user_id="u1",
        _perm=None,
        service=service,
    )

    assert out["already_existed"] is True
    assert [w["quantity"] for w in out["quantity_warnings"]] == ["NetVolume"]
