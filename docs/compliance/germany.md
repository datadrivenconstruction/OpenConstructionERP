# Germany: XRechnung, ZUGFeRD / Factur-X, GAEB

## E-invoice

| Format | Status |
|---|---|
| XRechnung 3.0 (CII, BT-24 `urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0`) | export, passes KoSIT validator 1.6.3 with the XRechnung 3.0.2 configuration (2026-08-31): schema and schematron, ACCEPTABLE |
| EN 16931 CII, UBL 2.1 | export, ACCEPTABLE in the same run |
| ZUGFeRD / Factur-X hybrid PDF (EN 16931 and XRECHNUNG levels) | export, PDF/A-3b clean in Mustang 2.26.0 (veraPDF profile) and the embedded XML valid |
| Peppol BIS Billing 3.0 UBL | export; the XRechnung scenario set has no Peppol scenario, so KoSIT cannot judge it; checked only by our own rules |

Specifications: https://www.xrechnung.org , https://www.ferd-net.de (ZUGFeRD), https://fnfe-mpe.org/factur-x/ (Factur-X), EN 16931 (CEN).

The invoice is built from the finance invoice; seller data comes from the e-invoice settings, the buyer from the contact. The document is refused before export, naming the rule, when a mandatory term is missing (including both parties' electronic address, BT-34 / BT-49).

Limits: ZUGFeRD levels MINIMUM, BASIC WL, BASIC and EXTENDED are not written, only EN 16931 and XRECHNUNG. Attachments (BG-24) and allowances/charges are not written. A hybrid PDF that prints CJK text uses a non-embeddable font and is then not PDF/A-3b. Inbound parsing exists; it is not validated by the runner.

## GAEB DA XML 3.3

| Phase | Status |
|---|---|
| X83 call for bids, X84 bid, X86 award | export, valid against the schemas published by GAEB (3.3, 2021-05) |
| X31 quantity determination (2023-01), X89 invoice | export, valid against the published schemas when run with `GAEB_XSD_DIR` |
| X81, X82, X85 | import only where the reader accepts them; no export |
| 3.4 (2026-09 schemas) | not supported; the files differ in namespace and are rejected by the 3.3 reader |

Import then export then import keeps ordinal, unit, quantity, price and text of every position (golden fixtures and round-trip tests). Limits: the bid (X84) carries no units or short texts, as the schema allows none; party addresses in X86 are placeholders to complete in the AVA tool.

Schemas are not redistributed; run `python backend/scripts/compliance_validators.py --help`.

Reproduce: `python backend/scripts/compliance_validators.py --kosit-jar ... --xrechnung-config ... --mustang-jar ... --gaeb-xsd-dir ...`; golden files in `backend/tests/fixtures/compliance`, tests `test_compliance_golden_*.py` run in CI with no network.
