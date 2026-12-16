# Integration contract: accounting, time tracking and CDE/ERP exchange

How an external accounting, payroll, time-tracking, CDE or ERP system talks to the platform. Keys, scopes, signed webhooks and retries are in [PARTNER_API.md](../PARTNER_API.md); this page lists what to call and which events to subscribe to. Paths are under `/api/v1/`; the interactive docs at `/api/docs` are the source of truth for schemas.

## Accounting (`/accounting-sync/`)

A connection holds one provider. API providers (`xero`, `qbo`) push over OAuth; file providers (`datev`, `journal`, `saft`) produce files.

| Step | Call |
| --- | --- |
| Create a connection | `POST /accounting-sync/connections` |
| Authorise (API providers) | `POST /accounting-sync/connections/{id}/oauth/start`, then `.../oauth/complete` |
| Map accounts and tax codes | `PUT /accounting-sync/connections/{id}/mappings`, or `POST .../mappings/template` |
| Preview what would be sent | `GET /accounting-sync/connections/{id}/documents`, `GET .../findings` |
| Push invoices and bills | `POST /accounting-sync/connections/{id}/push` |
| Pull payments back | `POST /accounting-sync/connections/{id}/pull-payments` |
| Download a file | `GET /accounting-sync/connections/{id}/export?kind=datev_postings\|datev_master\|journal_csv\|journal_xlsx\|saft` |
| Audit and retry | `GET .../log`, `POST /accounting-sync/log/{entry_id}/retry` |

Push is idempotent per document: a document already posted is skipped, and a failed one is retried from the log. Writes need the write permission, connection changes need admin.

## Time tracking (`/field-time/`)

An approved field timesheet is the authoritative record of actual labour and plant hours for a project day.

- Read: `GET /field-time/timesheets/`, `GET /field-time/timesheets/{id}/`, `GET /field-time/timesheets/summary/`.
- Export: `GET /field-time/timesheets/working-time.csv` for payroll and working-time records.
- Write from a field app: `POST /field-time/timesheets/`, `POST .../offline/` (replays queued entries, safe to repeat), then `submit`, `approve`, `reverse`.
- Events (webhook names): `field_time.timesheet_submitted`, `field_time.timesheet_approved`, `field_time.timesheet_reversed`, plus `field_time.clock_in` and `field_time.clock_out`. Each event is self-contained, so a payroll or ERP consumer does not need a second call.

## CDE and ERP exchange

- Pull: authenticate with an API key and read the module routes you need (`/projects/`, `/boq/`, `/costs/`, `/documents/`); list endpoints page with `limit` and `offset`.
- Push: subscribe a webhook to the events you care about (`GET /integrations/webhooks/events/`), verify `X-OE-Signature`, and de-duplicate on `X-OE-Delivery`.
- Agents: the MCP server exposes the same read surface to AI clients; see [mcp.md](mcp.md). Proposals from agents stay drafts until a person confirms them.
- Open formats: BOQ and cost data export as GAEB XML, XLSX and CSV; BCF is accepted and produced for model issues.

## Compatibility

Additive within a major version, as described in the partner guide: new fields, events and endpoints may appear, existing ones are not renamed or removed.
