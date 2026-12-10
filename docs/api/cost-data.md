# Reading cost data over the API

For scripts and services that need prices from the cost base, for example an estimating tool that adds a cost source to a model check. Read-only.

## Authentication

Create a key at `POST /api/v1/users/me/api-keys/` while signed in, and send it as `X-API-Key: <key>`. The key acts as its owner: the owner's role must hold `costs.read` (every role from viewer up does). Give the key a `permissions` list of `["costs.read"]` so it can read costs and nothing else. A key with another scope list is refused with 403. Create a separate key per integration and revoke it when the integration ends.

A bearer token from `POST /api/v1/users/auth/login/` works on the same routes.

## Routes a key can call

| Route | Use | Page size |
|---|---|---|
| `GET /api/v1/costs/` | Search by text (`q`), `region`, `category`, `unit`, `source`, catalogue | `limit` 1 to 100, default 50 |
| `GET /api/v1/costs/autocomplete/` | Short ranked list for a text of 2 characters or more | `limit` 1 to 200, default 20 |
| `GET /api/v1/costs/{id}` | One item with its resource breakdown | one |

Page through a long result with the `next_cursor` of one response, passed back as `cursor`. Use `lite=true` to leave out the per-item resource breakdown: a full item can be tens of kilobytes, and a lite page is far smaller. Every other route of the cost module, and every other module, still needs a bearer token.

Each item carries its code, description, unit, rate as a decimal string, currency, `region`, `source` and classification. Money is always a decimal string: parse it as a decimal, not a float.

## Limits

- Requests per minute: 200 per key by default (the server setting `API_RATE_LIMIT`). A key can be created with its own `rate_limit_per_min` from 1 to 6000.
- Every key response carries `X-RateLimit-Limit` and `X-RateLimit-Remaining`. Over the limit the server answers 429 with `Retry-After` in seconds. Wait that long; do not retry in a loop.
- A key can be limited to addresses with `allowed_cidrs`, and expires when you set an expiry.
- The limits belong to the server you call. On your own installation you set them; the public demo uses the defaults.

## What the data is, and what you may do with it

The price rows, their source, base year and licence terms are described on the cost data provenance page. Rows with `source=commercial` come from a licensed third-party base and carry that base's terms. Check the terms of the base before you pass its rows on to your own customers.

## Cost data for a model check

The platform links model elements to cost items and produces a priced bill of quantities (see [CAD and BIM workflow](./mcp.md#cad-and-bim-models-with-an-ai-client)). A service that checks a model and wants an elemental estimate calls the BIM routes with a bearer token for the quantities and this page's routes for the rates. The check against a building code is a validation rule set, not a price: see below.

## Building codes

A building code belongs to one country, so it is a country pack: `packs/<country>/rule_packs/`, composed from the neutral validation engine, written from the published code and marked as built or planned. The packs that exist today cover, among others, Saudi Arabia, South Africa, Turkey, Pakistan and China. A rule set that is marked planned runs no rule yet; the pack says so in its own file. A new country needs a contributor with the code text and a reviewer who knows it: see the pack contribution guide.
