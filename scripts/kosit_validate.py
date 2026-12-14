"""Check e-invoice files against the official XRechnung validator configuration.

The KoSIT validator is a Java tool; the same rules ship as XSLT in the
configuration bundle, so this script runs them with a Python XSLT engine and
needs no Java. Set ``XRECHNUNG_VALIDATOR_DIR`` to the unpacked
``xrechnung-3.0.x-validator-configuration`` bundle (itplr-kosit/validator-configuration-xrechnung
on GitHub) and install ``saxonche`` and ``lxml``.

    python scripts/kosit_validate.py invoice.xml [more.xml ...]

Exit code 1 when any file has a fatal finding. Not a runtime dependency of the
platform; used by the e-invoice tests when the bundle is present, and by hand.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_XSD = {
    "CrossIndustryInvoice": "resources/cii/16b/xsd/CrossIndustryInvoice_100pD16B.xsd",
    "Invoice": "resources/ubl/2.1/xsd/maindoc/UBL-Invoice-2.1.xsd",
    "CreditNote": "resources/ubl/2.1/xsd/maindoc/UBL-CreditNote-2.1.xsd",
}
_EN_XSL = {
    "CrossIndustryInvoice": "resources/cii/16b/xsl/EN16931-CII-validation.xsl",
    "Invoice": "resources/ubl/2.1/xsl/EN16931-UBL-validation.xsl",
    "CreditNote": "resources/ubl/2.1/xsl/EN16931-UBL-validation.xsl",
}
_XR_XSL = {
    "CrossIndustryInvoice": "resources/xrechnung/3.0.2/xsl/XRechnung-CII-validation.xsl",
    "Invoice": "resources/xrechnung/3.0.2/xsl/XRechnung-UBL-validation.xsl",
    "CreditNote": "resources/xrechnung/3.0.2/xsl/XRechnung-UBL-validation.xsl",
}
_SVRL = {"s": "http://purl.oclc.org/dsdl/svrl"}


def validate(path: Path, bundle: Path) -> list[tuple[str, str, str]]:
    """Return ``(rule id, severity, text)`` for every failed check, XSD errors included."""
    from lxml import etree
    from saxonche import PySaxonProcessor

    data = path.read_bytes()
    kind = etree.QName(etree.fromstring(data)).localname
    out: list[tuple[str, str, str]] = []
    schema = etree.XMLSchema(etree.parse(str(bundle / _XSD[kind])))
    if not schema.validate(etree.fromstring(data)):
        out += [("XSD", "fatal", str(e.message)[:200]) for e in schema.error_log][:8]
    sheets = [_EN_XSL[kind]]
    if b"xeinkauf.de:kosit:xrechnung" in data:
        sheets.append(_XR_XSL[kind])
    with PySaxonProcessor(license=False) as proc:
        xslt = proc.new_xslt30_processor()
        for sheet in sheets:
            svrl = etree.fromstring(
                xslt.compile_stylesheet(stylesheet_file=str(bundle / sheet))
                .transform_to_string(source_file=str(path))
                .encode()
            )
            for failed in svrl.findall(".//s:failed-assert", _SVRL):
                out.append(
                    (
                        failed.get("id") or "?",
                        failed.get("flag") or "fatal",
                        " ".join("".join(failed.itertext()).split())[:200],
                    )
                )
    return out


def main(argv: list[str]) -> int:
    bundle = os.environ.get("XRECHNUNG_VALIDATOR_DIR")
    if not bundle or not argv:
        print(__doc__)
        return 2
    bad = False
    for name in argv:
        findings = validate(Path(name), Path(bundle))
        fatal = [f for f in findings if f[1] in ("fatal", "error")]
        bad = bad or bool(fatal)
        print(f"{name}: {'OK' if not findings else f'{len(fatal)} fatal, {len(findings) - len(fatal)} other'}")
        for rule, flag, text in findings:
            print(f"  {rule} [{flag}] {text}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
