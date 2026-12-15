# Connect AI agents with MCP

OpenConstructionERP has a built-in [Model Context Protocol](https://modelcontextprotocol.io) server. Any MCP
client can read your projects, bills of quantities, cost database, schedules, documents, validation results,
change orders and invoices, and can leave drafts that a person accepts or rejects.

[Deutsch](MCP.de.md) · [Русский](MCP.ru.md)

## What an agent can and cannot do

- It acts as the user whose API key it holds. Project access, folder permissions and roles apply exactly as in
  the browser, because every tool reads through the same REST endpoint the app uses.
- It cannot change, approve or delete anything. The three writing tools only create drafts with a confidence
  (0 to 1) and a rationale. A person reviews them under Settings, Developer, MCP server.
- An API key with scopes narrows the agent further. A key used for MCP needs the scope `mcp_server.use`, plus
  the read scopes of the tools it should reach (for example `boq.read`, `costs.read`), plus `mcp_server.draft`
  to leave drafts.

## Connect

1. Settings, Developer: check that the MCP server card says **On** (an administrator can switch it).
2. In the same tab create an API key (`oe_...`).
3. Add the server to your MCP client.

Remote (Streamable HTTP), for clients that connect to a URL:

```json
{
  "mcpServers": {
    "openconstructionerp": {
      "type": "http",
      "url": "https://erp.example.com/mcp",
      "headers": { "Authorization": "Bearer oe_YOUR_API_KEY" }
    }
  }
}
```

Local process (stdio), for clients that start a command. The command relays to your instance; it holds no data:

```json
{
  "mcpServers": {
    "openconstructionerp": {
      "command": "uvx",
      "args": ["openconstructionerp", "mcp"],
      "env": {
        "OPENCONSTRUCTIONERP_URL": "https://erp.example.com",
        "OPENCONSTRUCTIONERP_TOKEN": "oe_YOUR_API_KEY"
      }
    }
  }
}
```

With the package installed (`pip install openconstructionerp`) the same relay is `openconstructionerp-mcp`.

Discovery: `GET /.well-known/mcp.json` returns the server card (endpoint, auth, tool list). The server is listed
in the MCP Registry as `io.github.datadrivenconstruction/openconstructionerp`.

## Tools

| Tool | What it returns |
|---|---|
| `list_projects` | Projects you can open: id, name, code, status, country, currency, standard |
| `get_project_summary` | One project: facts, BOQ totals, schedules, change order totals, latest validation, open RFIs |
| `list_boqs` | Bills of quantities with direct cost, markups, tax and grand total |
| `get_boq_positions` | Lines of one BOQ: ordinal, description, unit, quantity, rate, total; filter by text, unit, section, missing rate |
| `search_cost_database` | Cost items (CWICR and loaded catalogues) with unit, rate, currency, region |
| `list_schedules`, `list_schedule_activities` | Schedules and their activities with dates, durations, progress, float |
| `list_documents` | Document metadata: category, discipline, drawing number, revision, CDE state |
| `get_validation_results` | Validation reports, or the failed rules of one report |
| `list_change_orders` | Change orders with cost and time impact, plus a summary |
| `get_invoices_summary` | Invoice totals by direction, status and currency, plus the latest ten |
| `list_rfis` | RFIs with status, ball in court and due date |
| `list_drafts` | Drafts left through MCP and their review state |
| `suggest_boq_position` | Draft BOQ line (not added until accepted) |
| `draft_rfi` | Draft RFI (becomes an RFI in draft status when accepted) |
| `draft_note` | Draft note, for example the findings of an estimate check |

Lists are paged: each answer has `next_cursor`; pass it back as `cursor`. Money is a decimal string next to its
currency code, and amounts in different currencies are never added together.

Resources: `oce://docs/data-model` (how the records relate) and `oce://docs/estimate-check`.
Prompts: `check_estimate_against_cost_database` and `summarize_project_status`.

## Administration

- The module is `oe_mcp_server` and can be switched off under Settings, Modules or with the card. When it is
  off, `/mcp` and the server card answer 404.
- The transport is stateless: no session is kept between requests and nothing runs in the background. The
  SDK is loaded on the first request, so an instance nobody connects to pays no memory for it.
- Each REST call made by a tool times out after 20 seconds and each tool call after 45 seconds.
- Accepting a draft creates the record with the reviewer's own permissions; a reviewer who may not add BOQ
  lines cannot accept a BOQ line draft.
