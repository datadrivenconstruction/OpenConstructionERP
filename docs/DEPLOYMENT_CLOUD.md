# Cloud deployment and partner setup

For implementation partners and IT teams who run OpenConstructionERP for one or many companies on a cloud. It is vendor neutral. Microsoft Azure has its own page with commands: [install/azure.md](install/azure.md). For a German cloud with one isolated instance per company, see `deploy/terraform/stackit`.

**What has been checked.** The facts about the application (one replica, PostgreSQL, health route, settings) come from the source and from the Azure page. The AWS service names below are a mapping, not a tested walkthrough: we have not run the platform on AWS ourselves. Report anything that differs.

## The shape of a deployment

- One container (the unified image) or one Python process, **exactly one replica**. Start-up creates the tables and runs migrations, so two instances starting together can race. Do not scale out.
- PostgreSQL 16 as the only required dependency. Managed PostgreSQL is recommended; the embedded one is for single-user desktop use.
- A data folder (`/data` in the image) for uploads, the vector store and converter output. It must survive restarts: a managed disk, not container storage.
- A reverse proxy or load balancer for TLS. The app does not terminate TLS. Follow the four proxy settings in [deploy/docker/README.md](../deploy/docker/README.md): body size 2 GB, `.mjs` MIME type, WebSocket upgrade, and `ALLOWED_ORIGINS` set to the public address.
- Health: `GET /api/health` reports version, module count and whether the database revision is current.
- Linux `amd64` image. Sizing starting point: 2 vCPU, 8 GiB memory (core needs 3 GiB on a dedicated machine), 64 GiB database storage, 64 GiB data disk.

## Service mapping

| Need | Azure (see page) | AWS | Self-hosted |
|---|---|---|---|
| Application host | VM with Docker | EC2 with Docker (x86, not Graviton) | Any Linux VM |
| Database | Flexible Server | RDS for PostgreSQL 16, single AZ or Multi-AZ | PostgreSQL 16 on its own VM |
| Data folder | Managed disk | EBS volume, snapshots by Data Lifecycle Manager | Local disk or LVM snapshot |
| TLS and proxy | Reverse proxy on the VM | Application Load Balancer with ACM certificate, or proxy on the instance | Caddy or nginx |
| Secrets | Key Vault | Secrets Manager or SSM Parameter Store | `.env` with mode 600, vault copy |
| Logs | Monitor | CloudWatch | journald and your log stack |

Do not use auto scaling groups, Fargate with more than one task, or a serverless database tier that pauses. One instance, one database.

## Several clients (multi-client)

The supported model is **one isolated instance per client**: own database, own data folder, own secrets, own address. It is the model that gives each client their own backup, upgrade date and region, and it keeps one client's data out of reach of another.

- Name things by client: `acme-erp`, `acme-db`, `acme-data`. Keep one record per client with version, region, backup status and owner.
- One RDS or Flexible Server instance per client for strict separation. Several databases on one server are acceptable when the clients agree and each has its own database user.
- Do not run two clients in one database. The platform is not a shared multi-tenant SaaS.
- Residency: put a client's resources in the region they need, and switch off cross-region copies unless they agree.
- Use infrastructure as code, so the tenth client is the same as the first. `deploy/terraform/stackit` is an example of the pattern.
- Licence: the platform is AGPL-3.0, whose network clause (section 13) applies when you run a modified version for other people. For an arrangement that does not fit it, read the [commercial licence](legal/COMMERCIAL-LICENSE.md) or write to info@datadrivenconstruction.io.

## Security checklist

- `JWT_SECRET` and the database password are random, long, and different per client. The stack refuses to start without them.
- Database not reachable from the internet; only the app host can reach it. Encrypt volumes and enable TLS to the database.
- Only ports 80 and 443 are open to users; the app port is bound to loopback behind the proxy (`OE_BIND=127.0.0.1`).
- Sign-in with your identity provider where the client has one (OIDC is supported, see the Azure page for Entra ID and [scim.md](scim.md); SAML only through an OIDC bridge in front of your identity provider).
- Roles are checked on the server. Give integrations a dedicated viewer account.
- Outside calls (AI, maps, converter downloads) happen only for features switched on. List them for clients with strict egress rules.
- Report vulnerabilities as described in [SECURITY](../SECURITY.md).

## Backups

- Database: managed automatic backups with point-in-time restore, plus a nightly `pg_dump -Fc` to storage you control in the same region.
- Data folder: scheduled disk snapshot, taken at the same time as the database restore point.
- Keep `.env` and the secrets in a vault. They are not in any backup.
- Monitor freshness with [backup-monitoring.md](backup-monitoring.md). Restore into a spare environment once per quarter and write down the time it took.

## Upgrades

1. Backup (database restore point and disk snapshot). Read the release notes.
2. Upgrade a staging copy of the client first when you have one.
3. Pin the image version in the compose file, change it, `docker compose pull app && docker compose up -d app`. The app migrates its own schema on start; expect a short downtime and plan it with the client.
4. Check `/api/health` and open one project.
5. To go back, restore the backup together with the old image. Never start an older image on a migrated database.

Never use the `latest` tag in a client environment. Roll out client by client, not all at once.

## Partner onboarding checklist

Before the first client:

- [ ] Read [Getting started](getting-started.md), this page and the page for your cloud.
- [ ] A staging environment that follows this page, upgraded before every client.
- [ ] Backup and restore rehearsed once, with timings recorded.
- [ ] A client register: client, region, version, owner, backup check, next upgrade.
- [ ] Licence route agreed (AGPL with source offer, or commercial).
- [ ] Partner pack for the client's country chosen or planned: [partner-packs/README.md](partner-packs/README.md).

For each client:

- [ ] Region and data residency written down and confirmed with the client.
- [ ] Own database, data disk, secrets and DNS name created from the template.
- [ ] TLS works, `ALLOWED_ORIGINS` matches, `/api/health` is green.
- [ ] Admin account created, sign-in method agreed, roles set.
- [ ] Country pack applied, cost database loaded, one demo project opened.
- [ ] Backup running and watched; first restore test scheduled.
- [ ] Upgrade window and contact person agreed.

## Escalation

1. Your own runbook first: health route, server log, `openconstructionerp doctor`, [Installation help](INSTALL_TROUBLESHOOTING.md).
2. A reproducible bug: a GitHub issue with the version, the steps and the log. Never put client data or secrets in it.
3. A vulnerability: privately, see [SECURITY](../SECURITY.md).
4. Commercial support, onboarding help or a service agreement for partners: info@datadrivenconstruction.io.
