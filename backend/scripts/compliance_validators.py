"""Run the official free validators over the documents the product writes.

Nothing is sent anywhere: every tool runs locally from files you download once.

    python scripts/compliance_validators.py --java java --kosit-jar validator.jar \
        --xrechnung-config xrechnung-config-dir --mustang-jar Mustang-CLI.jar \
        --gaeb-xsd-dir gaeb-3.3-xsd-dir --ubl-xsd-dir ubl-2.1/xsd

Downloads (free): KoSIT validator and XRechnung configuration
https://github.com/itplr-kosit/validator , https://github.com/itplr-kosit/validator-configuration-xrechnung ;
Mustang CLI https://github.com/ZUGFeRD/mustangproject ; GAEB schemas https://www.gaeb.de ;
UBL 2.1 https://docs.oasis-open.org/ubl/os-UBL-2.1/ .
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--java", default="java")
    ap.add_argument("--kosit-jar")
    ap.add_argument("--xrechnung-config")
    ap.add_argument("--mustang-jar")
    ap.add_argument("--gaeb-xsd-dir")
    ap.add_argument("--ubl-xsd-dir")
    a = ap.parse_args()
    from lxml import etree
    from tests.unit._compliance_samples import einvoice_invoice, einvoice_lines, gaeb_bill

    from app.modules.boq.router import build_gaeb_xml
    from app.modules.einvoice import render_einvoice
    from app.modules.einvoice.service import render_einvoice_pdf

    work = Path(tempfile.mkdtemp(prefix="oce-compliance-"))
    # The validators probe stdin for piped input; Windows refuses that on NUL, an empty file is fine.
    empty = work / "stdin.txt"
    empty.write_text("")
    failed = 0
    xml_files, pdf_files = [], []
    for prof in ("xrechnung", "en16931", "zugferd", "facturx", "ubl"):
        f = work / f"{prof}.xml"
        f.write_bytes(render_einvoice(invoice=einvoice_invoice(), line_items=einvoice_lines(), profile=prof)[2])
        xml_files.append(f)
    for prof in ("xrechnung", "zugferd", "facturx"):
        f = work / f"{prof}.pdf"
        f.write_bytes(render_einvoice_pdf(invoice=einvoice_invoice(), line_items=einvoice_lines(), profile=prof)[2])
        pdf_files.append(f)
    if a.kosit_jar and a.xrechnung_config:
        cfg = Path(a.xrechnung_config)
        out = subprocess.run(
            [
                a.java,
                "-jar",
                a.kosit_jar,
                "-s",
                str(cfg / "scenarios.xml"),
                "-r",
                str(cfg),
                "-o",
                str(work / "rep"),
                *map(str, xml_files),
            ],
            capture_output=True,
            text=True,
            stdin=empty.open(),
            check=False,
        ).stdout
        for line in out.splitlines():
            if line.startswith("|") and ("ACCEPTABLE" in line or "REJECT" in line):
                print("KoSIT", line)
                failed += "REJECT" in line
    if a.mustang_jar:
        for f in pdf_files:
            out = subprocess.run(
                [a.java, "-jar", a.mustang_jar, "--action", "validate", "--source", str(f)],
                capture_output=True,
                text=True,
                stdin=empty.open(),
                check=False,
            ).stdout
            ok = len(re.findall(r'<summary status="valid"/>', out)) >= 3 and "invalid" not in out
            print("Mustang+veraPDF", f.name, "valid" if ok else "INVALID")
            failed += not ok
    if a.gaeb_xsd_dir:
        d = Path(a.gaeb_xsd_dir)
        for fmt in ("x83", "x84", "x86"):
            schema = etree.XMLSchema(etree.parse(str(d / f"GAEB_DA_XML_{fmt[1:]}_3.3_2021-05.xsd")))
            doc = etree.fromstring(
                build_gaeb_xml(gaeb_bill(), project_name="Demo", project_currency="EUR", gaeb_format=fmt).encode()
            )
            ok = schema.validate(doc)
            print("GAEB XSD", fmt, "valid" if ok else f"INVALID {schema.error_log[:1]}")
            failed += not ok
    if a.ubl_xsd_dir:
        schema = etree.XMLSchema(etree.parse(str(Path(a.ubl_xsd_dir) / "maindoc" / "UBL-Invoice-2.1.xsd")))
        for f in Path(__file__).resolve().parents[1].glob("tests/fixtures/compliance/zatca/*_unsigned.xml"):
            ok = schema.validate(etree.parse(str(f)))
            print("UBL 2.1 XSD", f.name, "valid" if ok else "INVALID")
            failed += not ok
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
