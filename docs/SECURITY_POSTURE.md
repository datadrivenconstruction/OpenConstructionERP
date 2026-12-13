# Security posture for sensitive projects

For teams that coordinate models and documents for critical infrastructure and need to answer a client's security questionnaire. Everything here describes what the product does; vulnerability reporting is in [SECURITY.md](../SECURITY.md).

## Where data lives

- Self-hosted: the application, its database and uploaded files run on infrastructure you control. Project content stays on your server.
- CAD and BIM conversion runs locally with the DDC converters on your server; models are not sent to an outside conversion service.
- The AI assistant is optional and off until you add a provider key. With a local provider (Ollama or vLLM at an address you enter) nothing leaves your network. With a hosted provider, only what you send to the assistant goes to that provider; the list is in [Privacy](legal/PRIVACY.md), section 5. Leave AI unconfigured for projects that must not use it.
- Outbound calls from the server can be limited at your firewall; the platform needs none to run once installed, apart from the ones you configure (AI provider, e-mail, webhooks).

## Access control

- Role-based access with least-privilege defaults, see [Role-based access](user-guide/role-based-access.md). Users see only the projects they own or belong to.
- Single sign-on and provisioning: SAML and OIDC sign-in, and SCIM 2.0 provisioning so leavers lose access, sessions and API keys at once ([SCIM](scim.md)).
- Passwords are hashed with bcrypt; transport uses TLS 1.2 or newer behind your reverse proxy.

## Automation without broad access

- API keys act as their owner and never more; scopes narrow them, and each key can have an expiry, a rate limit and an allow-list of networks (`allowed_cidrs`). Keys can be rotated with an overlap window ([Partner API](PARTNER_API.md)).
- An MCP endpoint lets approved tools drive the platform; give it a key with the narrowest scopes.
- Outgoing webhooks are HMAC-signed with a timestamp, require https and refuse internal addresses.

## Traceability and recovery

- The audit log records who changed what, including API key and SCIM events; key secrets are never logged.
- Backups and their monitoring: [Backup monitoring](backup-monitoring.md). Database encryption at rest is a deployment choice we recommend for self-hosters.

## Checklist for a locked-down deployment

1. Run behind your own TLS reverse proxy and set `TRUSTED_PROXIES`.
2. Use SSO plus SCIM so accounts follow your identity provider.
3. Issue one scoped, expiring API key per integration with `allowed_cidrs`.
4. Leave the AI provider unset, or point it at a local model.
5. Block outbound traffic you do not need and enable encrypted storage and backups.
