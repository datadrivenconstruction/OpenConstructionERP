"""The KoSIT CI job validates what scripts/einvoice_kosit_samples.py writes.

These checks keep the sample set honest offline: every construction scenario
builds in both syntaxes, carries the XRechnung 3.0 guideline, and the set still
covers the document types the job is meant to prove.
"""

import importlib.util
from pathlib import Path
from xml.etree import ElementTree as ET

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "einvoice_kosit_samples.py"


def _load():
    spec = importlib.util.spec_from_file_location("einvoice_kosit_samples", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_every_scenario_builds_in_cii_and_ubl(tmp_path):
    mod = _load()
    written = mod.write_samples(tmp_path)
    assert len(written) == len(mod.XML_PROFILES) * len(mod.scenarios())
    for path in written:
        text = path.read_text(encoding="utf-8")
        if path.name.endswith(("-cii.xml", "-ubl.xml")):
            assert "urn:xeinkauf.de:kosit:xrechnung_3.0" in text, path.name
        ET.fromstring(path.read_bytes())


def test_hybrid_pdfs_are_written_for_each_scenario(tmp_path):
    mod = _load()
    pdfs = mod.write_hybrid_pdfs(tmp_path)
    assert len(pdfs) == len(mod.PDF_PROFILES) * len(mod.scenarios())
    assert all(p.read_bytes().startswith(b"%PDF") for p in pdfs)


def test_sample_set_covers_the_construction_document_types(tmp_path):
    mod = _load()
    codes = set()
    for path in mod.write_samples(tmp_path):
        if path.name.endswith("-cii.xml"):  # one syntax is enough for type codes
            root = ET.fromstring(path.read_bytes())
            codes.add(root.find(".//{*}ExchangedDocument/{*}TypeCode").text)
    assert {"380", "386", "875", "877", "381"} <= codes
