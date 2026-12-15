# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Server instructions, resources and prompts the MCP server offers (pure data)."""

from __future__ import annotations

from dataclasses import dataclass

SERVER_NAME = "io.github.datadrivenconstruction/openconstructionerp"
SERVER_TITLE = "OpenConstructionERP"
DOCS_URL = "https://github.com/datadrivenconstruction/OpenConstructionERP/blob/main/docs/MCP.md"

INSTRUCTIONS = """\
OpenConstructionERP is a construction estimating and project platform. You act as the signed-in user and
see exactly what they see.

Typical path: list_projects -> get_project_summary -> list_boqs -> get_boq_positions, then
search_cost_database to check or price lines. Money is a decimal string next to a currency code; never add
amounts in different currencies. Quantities always come with their unit.

You cannot change records. To propose a change use suggest_boq_position, draft_rfi or draft_note with a
confidence between 0 and 1 and a short rationale naming your source; a person accepts or rejects it in the
app. Check list_drafts first so you do not repeat a suggestion.

Lists are paged: pass next_cursor back as cursor. Read the resource oce://docs/data-model once for how the
records relate.
"""

DATA_MODEL = """\
# OpenConstructionERP data model (for agents)

- **Project**: the container. Has a currency (ISO 4217), a country and region, a classification standard
  (DIN 276, NRM, MasterFormat and others) and a status. Every other record below belongs to one project.
- **BOQ (bill of quantities / estimate)**: a project has several (base estimate, variants, variation bills).
  Totals: direct cost, markups, tax, grand total, all in the project currency.
- **Position**: one line of a BOQ. ordinal (e.g. 02.01.0030), description, unit, quantity, unit_rate,
  total = quantity x unit_rate. Sections are positions whose children carry parent_id. source says how the
  line was entered (manual, cwicr, gaeb_import, ai_match, ...); confidence is set for AI-made lines.
- **Cost item**: an entry of the cost database (CWICR and loaded catalogues): code, description, unit,
  rate, currency, region. Rates are regional: compare only within the project's region and currency.
- **Schedule / activity**: programmes with activities (WBS code, dates, duration in days, progress percent,
  float, critical flag). Activities can link BOQ positions.
- **Document**: files with metadata (category, discipline, drawing number, revision, CDE state).
  Folder permissions hide restricted folders.
- **Validation report**: the result of running rule sets (e.g. DIN 276 completeness, BOQ quality) against
  a target such as a BOQ: status, score, and per-rule results with severity and a suggestion.
- **Change order**: a priced change with cost impact (currency) and schedule impact (days) and an approval
  status.
- **Invoice**: payable or receivable, with net, tax and gross amounts in its own currency.
- **RFI**: a request for information with a ball-in-court and a due date.
- **Draft (this server)**: an AI suggestion (BOQ line, RFI, note) with confidence and rationale, pending
  until a person accepts or rejects it.

Units are written as the user entered them (m, m2, m3, kg, t, pcs, lsum, hr). Never convert silently.
"""

ESTIMATE_GUIDE = """\
# How to check an estimate

1. get_boq_positions for the BOQ, page through all lines (or filter with unpriced_only=true first).
2. For each priced line, search_cost_database with the key words of the description, the same unit and the
   project's region. Compare unit_rate with the rates found. Flag lines more than 25 percent away and lines
   whose unit does not match any candidate.
3. For lines without a rate, propose one with suggest_boq_position only when a candidate matches the unit
   and the description well; say which cost code you used and how sure you are.
4. Summarise findings with draft_note: counts, the ten largest deviations by money, and open questions.
"""


@dataclass(frozen=True)
class ResourceSpec:
    """A static document an agent can read."""

    uri: str
    name: str
    title: str
    description: str
    text: str
    mime_type: str = "text/markdown"


@dataclass(frozen=True)
class PromptArg:
    """One prompt argument."""

    name: str
    description: str
    required: bool = True


@dataclass(frozen=True)
class PromptSpec:
    """A ready-made task an MCP client can offer its user."""

    name: str
    title: str
    description: str
    arguments: tuple[PromptArg, ...]
    template: str

    def render(self, args: dict[str, str]) -> str:
        """Fill the template; missing optional arguments become empty."""
        values = {a.name: str(args.get(a.name, "") or "") for a in self.arguments}
        return self.template.format(**values)


RESOURCES: tuple[ResourceSpec, ...] = (
    ResourceSpec(
        uri="oce://docs/data-model",
        name="data-model",
        title="Data model overview",
        description="How projects, BOQs, positions, cost items, schedules, documents and drafts relate.",
        text=DATA_MODEL,
    ),
    ResourceSpec(
        uri="oce://docs/estimate-check",
        name="estimate-check",
        title="How to check an estimate",
        description="Step by step method to compare a BOQ with the cost database and report findings.",
        text=ESTIMATE_GUIDE,
    ),
)

PROMPTS: tuple[PromptSpec, ...] = (
    PromptSpec(
        name="check_estimate_against_cost_database",
        title="Check estimate against cost database",
        description="Compare every priced line of a BOQ with the cost database and report deviations.",
        arguments=(
            PromptArg("boq_id", "Id of the bill of quantities to check."),
            PromptArg("region", "Cost region to compare with, e.g. DE_BERLIN. Empty = project region.", False),
        ),
        template=(
            "Check the bill of quantities {boq_id} against the cost database (region: {region}).\n"
            "Follow the resource oce://docs/estimate-check. Use get_boq_positions and search_cost_database. "
            "Report lines whose rate deviates more than 25 percent, lines without a rate, and unit mismatches, "
            "each with ordinal, description, unit, current rate, reference rate with its code, and currency. "
            "Do not change anything; if useful, leave a draft_note with your findings and a confidence."
        ),
    ),
    PromptSpec(
        name="summarize_project_status",
        title="Summarize project status",
        description="One-page status of a project: estimate totals, schedule, changes, open RFIs, validation.",
        arguments=(PromptArg("project_id", "Id of the project."),),
        template=(
            "Write a one-page status of project {project_id} for a site manager. Start with "
            "get_project_summary, then list_change_orders and list_rfis (status open) as needed. Give money "
            "with currency, durations in days, and name the three things that need a decision this week."
        ),
    ),
)

RESOURCES_BY_URI = {r.uri: r for r in RESOURCES}
PROMPTS_BY_NAME = {p.name: p for p in PROMPTS}
