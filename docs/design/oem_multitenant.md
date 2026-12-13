# Design note: OEM embedding and multi-tenant hosting (T14-14)

Status: design only, nothing is built. Decision needed from the founder before any code.

## Premise
A partner wants to embed the platform as an add-on inside its own AEC product for the partner's
client companies, with client and project data synced both ways. Today the platform is
single-tenant: the "tenant" is the owning user (`app/core/tenant_scope.py`), there is no tenant
or organisation entity and no tenant claim in the token.

## Triage
- Global need (hosted, several companies on one install, isolated): neutral platform work.
- One partner's embedding contract: licence and configuration, not code in core.
- Embedding as an add-on without multi-tenancy: possible today per client company with one
  deployment each (REST API, OIDC SSO, signed webhooks, SCIM).

## Parts and verdict
1. Tenant entity and tenant claim in the token (neutral, large; touches every repository).
   Ship first behind `tenant_scope`, module by module, each with an isolation test.
2. Per-tenant settings: market profile and module visibility already exist per company
   (`market_scope`); they move onto the tenant entity.
3. Client and project sync API: a neutral, idempotent upsert with an external id and a
   change feed over the existing webhooks. Partner mapping lives in configuration.
4. Embedding shell (iframe or module federation, theming, token hand-over): partner-specific,
   decline in core, document the SSO flow instead.
5. OEM licence: commercial, outside the repository. Needs a licence key check per tenant.

## Not done
No tenant entity, no sync API, no embedding shell, no licence enforcement. Estimated order:
1, then 3, then 5. Until then the supported path is one deployment per client company.
