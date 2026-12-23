"""Check hybrid PDFs and ZUGFeRD CII with the factur-x library (CI only).

Each PDF must carry its XML under the name the profile prescribes
(factur-x.xml, or xrechnung.xml for XRECHNUNG) and that XML must pass the
Factur-X EN 16931 XSD shipped with the pinned library. Each *-zugferd.xml
and *-facturx.xml is XSD-checked the same way.

Usage: python scripts/einvoice_facturx_check.py <xml_dir> <pdf_dir>
"""

from __future__ import annotations

import sys
from pathlib import Path

import facturx


def main(xml_dir: Path, pdf_dir: Path) -> int:
    failures: list[str] = []
    checked = 0
    for pdf in sorted(pdf_dir.glob("*.pdf")):
        expected = "xrechnung.xml" if pdf.stem.endswith("-xrechnung") else "factur-x.xml"
        try:
            name, xml = facturx.get_xml_from_pdf(pdf.read_bytes(), check_xsd=False)
            if name != expected:
                failures.append(f"{pdf.name}: embedded {name!r}, expected {expected!r}")
            facturx.xml_check_xsd(xml, flavor="factur-x", level="en16931")
        except Exception as exc:  # noqa: BLE001 - report every file, then fail
            failures.append(f"{pdf.name}: {exc}")
        checked += 1
    for xml_path in sorted([*xml_dir.glob("*-zugferd.xml"), *xml_dir.glob("*-facturx.xml")]):
        try:
            facturx.xml_check_xsd(xml_path.read_bytes(), flavor="factur-x", level="en16931")
        except Exception as exc:  # noqa: BLE001
            failures.append(f"{xml_path.name}: {exc}")
        checked += 1
    print(
        f"factur-x {facturx.__version__ if hasattr(facturx, '__version__') else ''}: {checked} checked, {len(failures)} failed"
    )
    for line in failures:
        print(f"::error::{line}")
    return 1 if failures or checked == 0 else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
