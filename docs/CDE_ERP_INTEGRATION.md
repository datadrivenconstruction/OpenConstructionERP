# CDE and ERP integration contract

Where a BIM/CDE platform ends and OpenConstructionERP starts, which side owns which data, and which interface carries it. It covers budgeting, quantity takeoff, progress tracking and verification.

## Ownership

| Data | System of record | The other side |
| --- | --- | --- |
| Models, drawings, containers, revisions, suitability and status codes | CDE | ERP holds a link or a read-only copy |
| Issues and clashes (BCF topics, comments, viewpoints) | Whichever side created the topic; the GUID is stable | The other side syncs by GUID, never by title |
| Quantities extracted from a model or sheet | ERP (takeoff) | CDE reads them |
| BOQ, unit rates, budget, commitments, cost to date | ERP | CDE reads them, never writes |
| Programme activities and percent complete | ERP (schedule) | CDE reads progress |
| Verification of work (inspection, sign-off) | ERP (inspections) | CDE reads the result |
| Users and roles | Identity provider through SCIM or OIDC | Both sides follow it |

Rule: one writer per record. If both sides must change a record, give each its own field and reconcile on the receiving side.

## Interfaces

All calls use an API key in `X-API-Key`. Create a key per integration, give it only the scopes below, and restrict it to the CDE host with `allowed_cidrs`. See [Partner API](PARTNER_API.md).

| Flow | Interface |
| --- | --- |
| Model and file exchange, issues | OpenCDE API under `/api/v1/opencde/` (Foundation 1.1 `auth`, `current-user`, `versions`; BCF 3.0 projects, topics, comments, viewpoints), and BCF files through the BCF module |
| Quantity takeoff out | `GET /api/v1/takeoff/measurements/export/?project_id=<id>&format=json` (scope `takeoff.read`); see [Takeoff dataset](TAKEOFF_DATASET.md) |
| BOQ and budget out | `GET /api/v1/boq/boqs/` and positions of a BOQ (scope `boq.read`); flat tables for BI at `/api/v1/bi-feed/feeds/<feed>.json` (scope `bi:read`, see [Data feeds](data-feeds.md)) |
| Progress out | `schedule.activity.progress_updated` webhook, or read activities from the `schedule_activities` feed |
| Push from ERP | Signed webhooks, see below |

## Events (ERP to CDE)

Subscribe a webhook endpoint (`POST /api/v1/integrations/webhooks/`, list names at `GET /api/v1/integrations/webhooks/events/`). Events that matter for this boundary:

| Purpose | Events |
| --- | --- |
| Budget and BOQ changes | `boq.position.created`, `boq.position.updated`, `boq.position.deleted`, `boq.boq.updated`, `costmodel.budget.generated`, `costmodel.budget_line.updated` |
| Progress | `schedule.activity.progress_updated`, `schedule.milestone.reached`, `schedule.activity.slipped` |
| CDE state | `cde.container.promoted`, `cde.container.published`, `cde.revision.published` |

Each delivery carries `X-OE-Signature`, `X-OE-Event` and a stable `X-OE-Delivery` id. De-duplicate on the delivery id; deliveries retry until acknowledged and arrive at least once.

## Rules for the integration

- Idempotency: key every write on the sender's id (`externalId`, BCF topic GUID, delivery id). A repeated message must not create a second record.
- Linking: store the ERP entity id on the CDE side and the CDE container or revision id on the ERP side; do not match on names.
- Verification: a CDE-side status change never marks work as verified. Verification is an ERP inspection result that the CDE reads.
- Failure: if the ERP is unreachable, the CDE queues events and replays them in order; webhooks from the ERP side retry on their own.
- Tenancy: a key sees only the projects its owner belongs to.

This document fixes the boundary. Field-level mapping for a specific partner is agreed per project on top of it.
