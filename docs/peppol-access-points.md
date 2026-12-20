# Peppol Access Point: provider options

OpenConstructionERP builds Peppol BIS Billing 3.0 and XRechnung documents itself
and validates them with the KoSIT validator in CI. Transport over the Peppol
network needs a certified Access Point (AP). The code talks to any AP through one
interface, `backend/app/modules/einvoice/peppol_transport.py` (`AccessPoint`:
`lookup`, `send`, `status`, `receive`, `acknowledge`). An in-memory implementation
backs tests and demos. A provider adapter is written once a provider is chosen.

Facts below were read on 2026-12-20 from the linked pages. Certification is as
the vendor states it, not yet checked against the OpenPeppol list of certified
providers; Storecove prices come only from third-party listings. "Not public" means
the vendor does not publish it; check before signing.

| Option | Pricing | API | Coverage / certification | Effort, lock-in |
|---|---|---|---|---|
| **Qvalia** | Monthly plans: €9 (25 msgs), €39 (100), €99 (1,000), €299 (5,000), €499 (12,000), €899 (30,000); overage €0.50-1. Receiving from the €99 plan. [pricing](https://qvalia.com/pricing) | API, sandbox and webhooks from the €39 plan. SMP lookup not stated. | Own certified AP + SMP (Swedish Peppol authority); 31 countries incl. DE, FR; French PDP "in progress". [compliance](https://qvalia.com/compliance) | Self-service, monthly, cancel anytime. |
| **Storecove** | Not public (per legal entity + per transaction; third-party listings disagree). [FAQ](https://www.storecove.com/us/en/mystorecove/faq/) | REST/JSON, sandbox on request, webhooks, archiving API. | Certified AP, ~30 countries; XRechnung, BIS 3, ZUGFeRD. | Test account, entity registration, contract for production. Exit terms not public. |
| **B2Brouter** | €0 (24 docs/year), €110/year, €300/year plus VAT. [pricing](https://www.b2brouter.net/global/pricing) | API exists ([XRechnung API](https://www.b2brouter.net/de/api-xrechnung/)); plan limits, sandbox and webhooks not confirmed. | Peppol AP, BIS 3 and XRechnung, ISO 27001. | Self-service. Lock-in not public. |
| **Tickstar (Galaxy Gateway)** | Not public; free test AP/SMP/API trial. [AP page](https://tickstar.com/services/peppol-access-point/) | REST transaction API, participant lookup API, SMP API. | Accredited AP, SMP-only and white-label AP; Europe, AU, NZ, SG, MY. | Also hosts a white-label AP if we later certify our own. |
| **Self-hosted (phase4 / phoss-ap, Apache-2.0)** | Software free. OpenPeppol (1-50 staff, AP only): sign-up €1,050 + annual €1,850 + certification €1,500, about €4,400 in year one. [fees](https://peppol.org/join/fees/) | Java AS4 library, no REST service. [phase4](https://github.com/phax/phase4) | Our own certification, PKI certificate, Peppol authority agreement; months of work. | Full control, no vendor lock-in, highest effort. |

## Recommendation

- Start with a hosted provider; self-hosting pays off only with many tenants.
- Small volume, public price list, API and webhooks: **Qvalia** (€39-99/month).
- Many countries and a mature REST API: **Storecove**, after a written quote.
- Lowest cost for occasional senders: **B2Brouter**, after confirming API limits.

## What the owner decides and does

1. Choose a provider (or "none for now"; XRechnung by email or upload portal stays available).
2. Sign up and sign the contract: the agent does not do this.
3. Create a sandbox API key and share it through the deployment secrets, not chat.
4. Then an adapter for that provider is implemented against `AccessPoint` and tested in the sandbox.
