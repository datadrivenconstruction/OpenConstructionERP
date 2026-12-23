"""BG-24 supporting documents, the GAEB X31 case in particular.

EN 16931 allows BT-125 content only for a fixed set of mime codes (BR-CL-24);
XRechnung adds application/xml only in its Extension. So an X31 (XML) is
referenced in the invoice XML (BT-122/BT-123) and travels inside the hybrid
PDF as a /Supplement associated file, while a PDF take-off sheet is embedded
in the XML itself.
"""

import base64
import importlib.util
import io
from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree as ET

from pypdf import PdfReader

from app.modules.einvoice import build_einvoice, render_einvoice
from app.modules.einvoice.pdf_embed import build_facturx_pdf
from app.modules.einvoice.service import gaeb_x31_document

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "einvoice_kosit_samples.py"


def _scenario():
    spec = importlib.util.spec_from_file_location("einvoice_kosit_samples", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    invoice, lines = mod.scenarios()["07-gaeb-x31-attached"]
    return deepcopy(invoice), deepcopy(lines), mod.X31


def test_cii_references_the_x31_and_embeds_only_allowed_content():
    invoice, lines, _ = _scenario()
    root = ET.fromstring(render_einvoice(invoice=invoice, line_items=lines, profile="xrechnung")[2])
    docs = root.findall(".//{*}ApplicableHeaderTradeAgreement/{*}AdditionalReferencedDocument")
    assert [d.find("{*}IssuerAssignedID").text for d in docs] == ["Aufmass_RE-2027-0007.x31", "Aufmassblatt-1"]
    assert all(d.find("{*}TypeCode").text == "916" for d in docs)
    assert docs[0].find("{*}AttachmentBinaryObject") is None  # application/xml is not a BR-CL-24 code
    blob = docs[1].find("{*}AttachmentBinaryObject")
    assert blob.get("mimeCode") == "application/pdf"
    assert base64.b64decode(blob.text).startswith(b"%PDF")


def test_ubl_carries_the_same_bg24():
    invoice, lines, _ = _scenario()
    root = ET.fromstring(render_einvoice(invoice=invoice, line_items=lines, profile="xrechnung_ubl")[2])
    refs = root.findall("{*}AdditionalDocumentReference")
    assert [r.find("{*}ID").text for r in refs] == ["Aufmass_RE-2027-0007.x31", "Aufmassblatt-1"]
    assert refs[0].find("{*}Attachment") is None
    assert refs[1].find("{*}Attachment/{*}EmbeddedDocumentBinaryObject").get("mimeCode") == "application/pdf"
    # BG-24 precedes the parties, as the UBL schema orders it.
    tags = [el.tag.split("}")[1] for el in root]
    assert tags.index("AdditionalDocumentReference") < tags.index("AccountingSupplierParty")


def test_hybrid_pdf_embeds_the_x31_as_a_supplement():
    invoice, lines, x31 = _scenario()
    pdf = PdfReader(io.BytesIO(build_facturx_pdf(build_einvoice(invoice=invoice, line_items=lines, profile="zugferd"))))
    names = pdf.trailer["/Root"]["/Names"]["/EmbeddedFiles"]["/Names"]
    keys = names[0::2]
    assert keys == sorted(keys, key=lambda k: k.encode())
    specs = {str(k): names[i * 2 + 1].get_object() for i, k in enumerate(keys)}
    assert specs["factur-x.xml"]["/AFRelationship"] == "/Alternative"
    x31_spec = specs["Aufmass_RE-2027-0007.x31"]
    assert x31_spec["/AFRelationship"] == "/Supplement"
    assert x31_spec["/EF"]["/F"].get_object().get_data() == x31
    assert len(pdf.trailer["/Root"]["/AF"]) == 3


def test_gaeb_x31_document_helper():
    doc = gaeb_x31_document(b"<GAEB/>", filename="LV.x31")
    assert (doc.id, doc.mime_code, doc.embeds_content) == ("LV.x31", "application/xml", False)


def test_undecodable_attachment_is_refused_not_dropped():
    import pytest

    from app.modules.einvoice.cii import EInvoiceError

    invoice, lines, _ = _scenario()
    invoice["metadata"]["einvoice"]["supporting_documents"][0]["content_base64"] = "not base64!!"
    with pytest.raises(EInvoiceError, match="not valid base64"):
        build_einvoice(invoice=invoice, line_items=lines, profile="xrechnung")
