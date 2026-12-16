# Frequently asked questions

## Install and start

**I installed it. How do I start the server?** The desktop app starts its own server when you open it; there is nothing to launch. For a pip install run `openconstructionerp serve`. By default it listens on localhost only. To reach it from other machines, for example on a VPS, run `openconstructionerp serve --host 0.0.0.0`. Docker users start the stack with `docker compose up -d`. See [Getting started](./getting-started.md) and [Install troubleshooting](./INSTALL_TROUBLESHOOTING.md).

**Where do I download the Mac app?** On the project's GitHub Releases page, in the latest release, as a `.dmg`. It is built for Apple Silicon only; on an Intel Mac use the pip or Docker route. The first launch needs the one-time step in [Desktop install](./desktop/INSTALL.md#macos).

**Is there an iOS app?** No. There is no native iPhone or iPad app. Open your server in Safari and use Share, then Add to Home Screen, to get an app-style icon.

**Can I make the text bigger?** Yes. Settings, Appearance has a text size choice (default, larger, large) that scales the whole interface. It is a personal choice and does not change what colleagues see.

**A cost database import runs out of memory.** See [Small servers](./cost-database-import.md#small-servers).

## The CAD and BIM converters

**What licence do the converters have?** The converters (RVT, IFC, DWG to structured data) are separate proprietary programs of DataDrivenConstruction, free for private and commercial use under the DataDrivenConstruction EULA that ships with each converter release. They are not under the AGPL that covers the platform itself, and they are not part of the platform's source. The details of what the Windows installer bundles are in the Bundled Converter section of [NOTICE](../NOTICE) and in [THIRD_PARTY_LICENSES](./legal/THIRD_PARTY_LICENSES.md). For terms beyond the EULA, such as redistribution, see [COMMERCIAL-LICENSE](./legal/COMMERCIAL-LICENSE.md) or write to info@datadrivenconstruction.io.

**Are there limits?** The converters have Windows builds only. The macOS and Linux packages carry no converter, so conversion needs a Windows machine. Read the EULA of the release you install for any usage terms; this page does not replace it.

## Cost data over the API

**Can a script read the cost database with an API key?** Not today. An `X-API-Key` is accepted only on a short list of routes (geo-hub OGC, inbound capture, the calendar feed) and the cost routes are not among them. Sign in at `POST /api/v1/users/auth/login/` and send the bearer token, then call `GET /api/v1/costs/` or `GET /api/v1/costs/autocomplete`. Use a dedicated user with a viewer role for integrations. The full rules are in [the API guide](./api/README.md#authentication).

## From a model to a bill of quantities

**How do model quantities reach the BOQ?** The chain has four steps.

1. Upload the model. The converter turns it into elements with volumes, areas and lengths.
2. Select elements in the 3D viewer and choose Add to BOQ. Link them to an existing position (the bill is shown by chapter) or create a new one.
3. The position takes its quantity from the linked elements and keeps the link to those elements.
4. Price the position from a cost base, then run validation.

A section can be linked too: right-click its header and choose the model entry. Details: [BIM to cost and carbon](./user-guide/bim-to-cost-and-carbon.md) and [Quantity takeoff](./user-guide/quantity-takeoff.md).

## Security when you host it yourself

**What protects a self-hosted install?** Sign-in uses signed tokens; the Docker stack refuses to start without `JWT_SECRET` and `POSTGRES_PASSWORD`. Access is role based and checked on the server. Login and other sensitive routes are rate limited, and the app sends a Content-Security-Policy header. API keys act as their owner and can only be narrowed. Your data stays on your server unless you turn on an outside service such as AI or maps.

**What do I have to do myself?** Put the server behind HTTPS, set strong secrets, keep the version current, back up the database, and restrict who can reach it (firewall or VPN). Report vulnerabilities privately as described in [SECURITY](../SECURITY.md).
