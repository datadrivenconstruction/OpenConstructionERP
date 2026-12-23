// E-invoice strings; they overlay the shared locale bundle of the same language.
export default {
  translation: {
    "einvoice.profile.zugferd": "ZUGFeRD 2.4",
    "einvoice.profile.facturx": "Factur-X 1.08",
    "data_paths.why.einvoice": "EN 16931 electronic invoice library with standalone validation and generation API. Supports CII (ZUGFeRD 2.4, Factur-X 1.08, XRechnung 3.0) and UBL (Peppol BIS Billing 3.0) syntaxes. The finance module uses this library to render persisted invoices; this module exposes the same capabilities as a standalone API for integrations and dry-run validation.",
    "howto.finance.tip.2": "E-invoices: the e-invoice action on an invoice row issues XRechnung or ZUGFeRD 2.4 and checks it first; a GAEB X31 take-off can travel with it. German businesses above 800,000 EUR turnover must issue them from 1 January 2027 - see the guide docs/e-invoicing-germany-2027.md.",
  },
};
