# Takeoff results as a dataset

Quantities measured on plans can be read by another system as a table, through the REST API or through a data feed. Use this for a consulting pilot, a BI tool or your own database.

## REST endpoint

    GET /api/v1/takeoff/measurements/export/?project_id=<id>&format=json

Send an API key in `X-API-Key` with the `takeoff.read` scope (see [Partner API](PARTNER_API.md)). The key owner must belong to the project; other projects return 404. `format=csv` returns `{"csv": "...", "count": n}` as text for spreadsheets; `format=json` returns the rows as a list.

Each row is one measurement:

| Field | Meaning |
| --- | --- |
| `id`, `project_id` | Row and project ids |
| `document_id`, `page` | The sheet the measurement sits on |
| `type` | Measurement kind (distance, area, count, ...) |
| `group_name`, `group_color` | The takeoff group it belongs to |
| `annotation` | Free text label |
| `measurement_value`, `measurement_unit` | The quantity and its unit |
| `depth`, `volume`, `perimeter`, `count_value` | Derived values where they apply |
| `scale_pixels_per_unit` | Sheet scale used |
| `linked_boq_position_id` | The BOQ position the quantity feeds, if linked |
| `is_deduction` | True for openings and other deductions |
| `created_by`, `created_at` | Author and time (ISO 8601) |

Totals per group are also at `GET /api/v1/takeoff/measurements/summary/?project_id=<id>`.

## Queryable by SQL or BI

Takeoff quantities that reach the BOQ appear in the `boq_positions` feed of [Data feeds](data-feeds.md) (CSV, Parquet or JSON, plus optional read-only PostgreSQL views), so a BI tool or a database can query them without calling the takeoff API. Use `linked_boq_position_id` to join measurements to positions.

## Pilot recipe

1. Create a key with `takeoff.read` and `bi:read`, limited to your host with `allowed_cidrs`.
2. Load the JSON export for each project into your database on a schedule, keyed on `id` so a repeat run updates rows instead of duplicating them.
3. Join to `boq_positions` on `linked_boq_position_id` for unit rates and totals.
