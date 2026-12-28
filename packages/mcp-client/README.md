# openconstructionerp-mcp

Connect an MCP client (a desktop assistant, an IDE, a coding agent or your own script) to a running
OpenConstructionERP server. The package is a small bridge with no dependencies: it speaks MCP over
stdio to the client and forwards each message to your server's `/api/v1/mcp` endpoint with your token.

The client acts as you and nothing more. It sees the projects your role and memberships allow, and
it never changes data directly: every write becomes a proposal that waits in **Agent proposals**
until a person applies it. Applied changes can be undone.

> The bridge is not published on npm. Run it from a checkout of this repository, as shown below. Do not
> install a package of this name from npm: it would not come from this project.

## 1. Get a token

In the ERP open **Settings > Integrations > AI clients (MCP)**, tick *Allow AI clients to connect*
and create a token. Copy it; it is shown once. Narrow it to a role and projects if you like.

## 2. Check the connection

```bash
OCERP_URL=https://erp.example.com OCERP_MCP_TOKEN=oe_... node packages/mcp-client/bin/openconstructionerp-mcp.js --check
```

It prints the server name and the number of tools, or the reason it could not connect.

## 3. Add it to your client

### Clients that launch stdio servers (most desktop and IDE clients)

Add this to the client's MCP server list (usually a JSON file named in its settings, under
`mcpServers` or `servers`), then restart the client:

```json
{
  "mcpServers": {
    "openconstructionerp": {
      "command": "node",
      "args": ["/path/to/OpenConstructionERP/packages/mcp-client/bin/openconstructionerp-mcp.js"],
      "env": {
        "OCERP_URL": "https://erp.example.com",
        "OCERP_MCP_TOKEN": "oe_..."
      }
    }
  }
}
```

Clients configured from a terminal command take the same three parts: command `node`, the full
path of `packages/mcp-client/bin/openconstructionerp-mcp.js` as the argument, and the two environment variables.

On Windows, write the path with forward slashes, for example
`"C:/OpenConstructionERP/packages/mcp-client/bin/openconstructionerp-mcp.js"`.

### Clients that speak streamable HTTP

These need no bridge. Point them at the server itself:

```json
{
  "mcpServers": {
    "openconstructionerp": {
      "type": "http",
      "url": "https://erp.example.com/api/v1/mcp",
      "headers": { "Authorization": "Bearer oe_..." }
    }
  }
}
```

## Options

| Variable / flag | Meaning |
| --- | --- |
| `OCERP_URL`, `--url` | Server address. `/api/v1/mcp` is added for you. |
| `OCERP_MCP_TOKEN` | The token. It is read only from the environment, never from arguments, so it does not appear in process lists. `--token-env NAME` reads another variable. |
| `OCERP_MCP_STAGES`, `--stages` | Tool stages to list (for example `setup,estimate`); default is the token's own. |
| `OCERP_MCP_TIMEOUT_MS` | Per-request timeout, default 60000. |
| `--check` | Connect, list tools and exit. |

The bridge writes only protocol messages to stdout and diagnostics to stderr. Answers keep the order
of requests. A server it cannot reach, a timeout or a rejected token comes back to the client as a
JSON-RPC error on the request that caused it.

## Security

- Revoke the token in the ERP and the client stops at once.
- Rate limits, project scope and the audit log are enforced by the server, not by this bridge.
- Prefer a token limited to the projects the agent needs and an expiry date.

Licence: AGPL-3.0-or-later, like the server.
