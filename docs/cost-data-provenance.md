# Cost data: provenance, licence, accuracy and your own country pack

What a rate in the cost database is, where it came from, under which terms you may use it, how far
to trust it, and how to publish a database for a country we do not ship. For the mechanics of
loading and importing see [importing your own cost database](./cost-database-import.md); for the
decisions behind a new database see [building a regional cost database](./US_COST_DATABASE_METHODOLOGY.md).

## Where a rate comes from

Every row in the cost database carries its origin, so a number on a bill can always be traced back.

| Field | Meaning |
|---|---|
| `source` | `cwicr` for the published regional bases, `commercial` for a licensed third-party base, `benchmark` for reference values, `custom` for rates you or your company entered |
| `region` | The region the rate is priced for (list them with `GET /api/v1/costs/regions/`) |
| `currency` | The currency the rate is stated in; a bill converts it with the project's frozen FX table |
| `classification` | The classification codes of the row (for example DIN 276 or MasterFormat) |

Regional price factors and resource prices keep a `source` text and an `effective_date`. A newer
factor is appended, never overwritten, so the price level of an old estimate stays reproducible.
The published regions are listed by `GET /api/v1/costs/available-databases/`.

## Licence

Three layers, each with its own terms:

1. **The platform code** is AGPL-3.0, see `LICENSE`. A commercial licence is available for use
   that AGPL does not fit, see `docs/legal/COMMERCIAL-LICENSE.md`.
2. **The published regional cost bases** are loaded from the DataDrivenConstruction datasets on
   Hugging Face. The terms printed on the dataset page are the terms of the data; read them before
   you redistribute rates outside your own organisation.
3. **Rates you import or type** stay yours. They live in your own database and the platform does
   not send them anywhere.

A pack you publish carries its own licence in its `pyproject.toml`; the platform does not impose
one on pack data beyond the AGPL co-brand rule in the [partner pack guide](./partner-packs/README.md).

## Accuracy

A rate is a reference, not a quotation.

- Published rates are regional averages for a standard specification. Site access, quantity,
  season, market heat and the contractor's own cost base move a real price, often by more than the
  difference between two published regions.
- Check the `effective_date` of the factor in force and escalate older rates with a regional
  factor before you rely on them.
- Resource-based rows (with components) are repriced from the resource price sheet of the region;
  flat rows are not. A row without components cannot explain its number.
- Run the validation rules before you issue a bill; they are part of the standard workflow.
- For a tender, replace the rates that matter most with supplier quotes. The ABC report of a bill
  (`GET /api/v1/boq/boqs/{boq_id}/abc-report/`) shows which positions carry about 80 percent of
  the cost, so that effort goes where it pays.

## Build your own country pack

A pack bundles a country's onboarding, classification, procurement profile, validation rules and
branding. Rates are separate data and load through the cost routes.

1. Collect rates with the decisions in the [methodology](./US_COST_DATABASE_METHODOLOGY.md):
   unit system, classification, currency, one price per resource per region, a recorded source and
   date for every row.
2. Load them as a catalogue: a spreadsheet through the import page or `POST /api/v1/costs/import/file/`,
   a system through `POST /api/v1/costs/bulk/`. Set `region` and `currency`.
3. Scaffold the pack, fill in the manifest and install it locally, following
   [creating and installing your own pack](./partner-packs/README.md#3a-creating-and-installing-your-own-pack)
   and the [manifest reference](./partner-packs/MANIFEST_REFERENCE.md).
4. Put national law, standards and contract forms in the pack, never in the platform core. A
   `packs/<country>*` folder next to the existing ones shows the layout.
5. Publish it to PyPI as described in the partner pack guide, with your own licence and the source
   and date of the rates in the pack README.

## API access

Cost routes live under `/api/v1/costs/`. Obtain a bearer token at `POST /api/v1/users/auth/login/`
and send `Authorization: Bearer <token>`. An API key (`X-API-Key`) is accepted only on the few
routes listed in the [API guide](./api/README.md#api-keys-headless-and-machine-to-machine-access);
the cost routes are not among them, so a scheduled job logs in with a service user instead.
Reading needs `costs.read`; writing rates needs `costs.create`.
