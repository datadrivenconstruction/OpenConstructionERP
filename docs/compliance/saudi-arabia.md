# Saudi Arabia: ZATCA e-invoicing (FATOORA, phase 2)

Supported: UBL 2.1 KSA profile for standard (B2B), simplified (B2C), credit and debit notes and prepayment; ICV and previous-hash chain; invoice hash over C14N 1.1; XAdES signature; QR (TLV, tags 1-9); CSR generation; offline rule checks; reporting and clearance client.

Validators run locally: the unsigned documents validate against the OASIS UBL 2.1 Invoice schema; the hash is cross-checked with an independent canonicalizer; signature verifies over the invoice hash. The ZATCA SDK (Java, Schematron 238-R3.x) could not be downloaded offline from the official site at the time of testing (the archive URLs return the site's not-found page), so SDK compliance output is not claimed. Run the SDK yourself on documents exported from the sandbox.

Specifications: https://zatca.gov.sa/en/E-Invoicing/ (XML Implementation Standard, Security Features Implementation Standards, Developer Portal sandbox).

Limits: production use needs a ZATCA-issued certificate per EGS unit; onboarding calls go to the ZATCA sandbox or production only when you configure them.
