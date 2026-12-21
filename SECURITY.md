# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in OpenConstructionERP,
please report it responsibly.

**DO NOT** open a public GitHub issue for security vulnerabilities.
Public disclosure before a fix is available puts users at risk.

### How to Report

1. **GitHub Security Advisories** (preferred):
   [Create a new advisory](https://github.com/datadrivenconstruction/OpenConstructionERP/security/advisories/new)

2. **Email:** `info@datadrivenconstruction.io`

### What to Include

- Description of the vulnerability
- Affected version (commit hash or release tag) and component
  (backend module, frontend, desktop client, Docker image)
- Steps to reproduce
- Potential impact (CIA classification and realistic scenarios)
- Suggested fix (if any)
- Your preferred credit attribution (or request for anonymity)

### Response Timeline

We follow coordinated disclosure:

| Action                | Target time                                              |
|-----------------------|----------------------------------------------------------|
| Acknowledgement       | 24 hours                                                 |
| Triage and severity   | 5 business days (we tell you if we cannot reproduce it)  |
| Fix: critical (CVSS 9.0+) | 72 hours                                             |
| Fix: high (CVSS 7.0-8.9)  | 14 business days                                     |
| Fix: medium and low   | Next regular release, at the latest 90 days              |
| Public disclosure     | After a fix is released; at the latest 120 days from report |

For actively exploited vulnerabilities, we shorten all stages and
publish a mitigation advisory as soon as one is available.

### Coordinated Disclosure

Please keep a finding private until the advisory is published or 120
days have passed, whichever comes first; we keep you informed at every
step. If a fix needs longer, we agree a new date with you rather than
letting the deadline pass in silence. We will not pursue legal action
over research done in good faith within this policy: testing your own
installation, touching no data that is not yours beyond what is needed
to show the issue, not degrading services operated by others, and
reporting privately to us.

### How We Handle a Confirmed Vulnerability

1. We confirm and rate it (CVSS 3.1, agreed with the reporter), and open
   a private GitHub Security Advisory so the reporter, the fix and the
   discussion stay in one place. An e-mailed report is copied into such
   an advisory, so every case has exactly one record. Any sign of
   exploitation moves the case to the regulatory track below at once.
2. We write the fix ourselves in the advisory's private fork, with a
   regression test that fails on the vulnerable code, and ship it in a
   patch release.
   Security updates are free for every supported version.
3. We publish the advisory with the fixed version and request a CVE
   through GitHub, so scanners can see it. The reporter is credited
   unless they ask us not to.
4. Users learn about the update through the release notes, the
   in-app update check and the advisory.

## Supported Versions

| Version track                   | Security updates                                     |
|---------------------------------|------------------------------------------------------|
| Latest release (21.x)           | Yes                                                  |
| Previous minor                  | Critical fixes only, for six months after superseded |
| Older releases                  | No - upgrade path published in release notes         |

The support period of the commercial edition and the location of the
software bill of materials for each release are described in
[docs/security/CRA.md](docs/security/CRA.md).

## Scope

**In scope:**

- Backend API (FastAPI services under `backend/app/`)
- Frontend web application (`frontend/`)
- Desktop client (`desktop/`)
- Official Docker images published by DataDrivenConstruction and
  the DDC-operated instance at `https://openconstructionerp.com`
- CLI tools distributed with the project
- Build and release automation that produces signed artefacts
  (`.github/workflows/release*.yml`, `signatures/`)

**Out of scope:**

- Vulnerabilities in third-party dependencies - report directly
  to the upstream vendor; we will update once a patched version
  is available.
- Social engineering of the maintainers, contributors, or customers.
- Issues that require an already-compromised user system or the
  user deliberately bypassing security controls.
- Self-XSS, denial-of-service via resource exhaustion on
  community-edition deployments.
- Issues restricted to configurations that contradict the
  self-hosting checklist below (e.g., default `JWT_SECRET`, HTTP
  instead of HTTPS).

## External Code and Pull Requests

For security reasons we do not merge external pull requests into the
codebase. When the community reports a bug, sends a patch, or proposes a
change, we re-implement the fix ourselves in our own sandbox and review it
before it ships. This keeps one audited source of truth for a platform that
companies run in production, and it avoids taking in code we have not written
and fully reviewed. We credit the original reporter in
[CONTRIBUTORS.md](CONTRIBUTORS.md) and in the project acknowledgments, and the
implementation is our own. The policy is enforced in continuous integration: a
guard rejects any pull request that contains commits not authored by
DataDrivenConstruction.

## Self-Hosting Security Checklist

If you deploy OpenConstructionERP on your own infrastructure:

- [ ] Change `JWT_SECRET` from the default value
- [ ] Use HTTPS (TLS 1.2+) in production - never expose HTTP
      publicly
- [ ] Set `APP_ENV=production` to disable debug endpoints
      (`/api/docs`, `/api/redoc`)
- [ ] Give PostgreSQL a strong password when you run your own
      server instead of the embedded one
- [ ] Restrict `ALLOWED_ORIGINS` to your actual domain
- [ ] Keep Docker images updated (`docker compose pull`)
- [ ] Back up your database regularly and test restores
- [ ] Review `.env` file permissions - readable only by the app
      user
- [ ] If using AI features, protect your provider API keys
      (OpenAI / Anthropic / Google / Mistral / Groq / DeepSeek) -
      never commit them to git

## Security Features

- JWT authentication with configurable expiration
- Password hashing with bcrypt
- CORS middleware with configurable origins
- SQL-injection prevention via SQLAlchemy ORM
- Input validation via Pydantic v2
- Rate limiting (configurable)
- Role-based access control (RBAC)
- Reproducible builds and signed release artefacts
  (see [Verifying a Release](#verifying-a-release))

## Verifying a Release

Every GitHub release carries `SHA256SUMS`, signed with Sigstore as
`SHA256SUMS.sig` and `SHA256SUMS.pem`. Download those three files next
to your installer, then run:

```
cosign verify-blob \
  --certificate SHA256SUMS.pem \
  --signature SHA256SUMS.sig \
  --certificate-identity-regexp 'https://github.com/datadrivenconstruction/OpenConstructionERP/.*' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  SHA256SUMS
sha256sum -c SHA256SUMS --ignore-missing
```

The first command proves the checksum list is ours, the second that
your download matches it. Both have to pass.

## Regulatory Reporting

Regulation (EU) 2024/2847 (Cyber Resilience Act) applies to the
commercial edition. Its vulnerability-reporting obligations have
applied since 11 September 2026. For a vulnerability in our product
that is being actively exploited we:

- send an early warning within 24 hours of becoming aware of it,
- send a vulnerability notification within 72 hours,
- send a final report within 14 days after a corrective measure is
  available,

For a severe incident having an impact on the security of the product
the same platform receives an early warning within 24 hours, an
incident notification within 72 hours and a final report within one
month after that notification. Both are
sent through the ENISA single reporting platform, to the CSIRT
designated as coordinator (in Germany the Federal Office for
Information Security, BSI). We also tell affected users how to
mitigate it, without waiting for the final report.

A software bill of materials in CycloneDX and SPDX format is attached
to every release. See [docs/security/CRA.md](docs/security/CRA.md).

The DDC-operated instance additionally complies with GDPR
Art. 33 personal-data-breach notification (72 hours to the
competent supervisory authority).

## No Bug Bounty

DataDrivenConstruction currently does not operate a paid
bug-bounty programme. We gratefully acknowledge responsible
researchers in the associated GitHub Security Advisories unless
anonymity is requested.

## Contact

All security communication: `info@datadrivenconstruction.io`.
Every installation also publishes this contact in machine-readable
form at `/.well-known/security.txt` (RFC 9116).
Where GitHub Security Advisories are available, please use that
channel for reports that include sensitive proof-of-concept
material.
