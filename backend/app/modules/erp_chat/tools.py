# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""ERP Chat tool definitions and handlers.

Each tool maps to a real ERP service call. Handlers return a dict with:
    renderer  - frontend component hint (e.g. "projects_grid", "boq_table")
    data      - structured payload for the renderer
    summary   - one-line human-readable summary for the AI

SECURITY: all project-scoped tools MUST call ``_require_project_access``
before touching data, otherwise any user could pass an arbitrary project_id
to enumerate data they don't own. Tool arguments are also validated via
``_parse_uuid`` and ``_parse_str`` helpers so malformed AI output produces
a clean error response instead of crashing the stream.
"""

import logging
import uuid
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


# ── Shared authorization + validation helpers ───────────────────────────────


class ToolAuthError(Exception):
    """Raised when a tool handler fails authorization or input validation."""


class ToolPermissionDenied(Exception):
    """Raised when the caller passes IDOR but lacks the role for a write tool.

    Distinct from :class:`ToolAuthError` (404-style, "you don't see this
    project") so the dispatcher can return a 403-shaped error card with a
    machine-readable ``i18n_key`` for the frontend to localize.
    """

    def __init__(self, i18n_key: str = "chat.error.manager_required") -> None:
        super().__init__(i18n_key)
        self.i18n_key = i18n_key


def _parse_uuid(raw: Any, field_name: str = "id") -> uuid.UUID:
    """Parse a UUID from tool arguments, raising ToolAuthError on failure."""
    if raw is None or raw == "":
        raise ToolAuthError(f"Missing required field '{field_name}'")
    try:
        return uuid.UUID(str(raw))
    except (ValueError, TypeError, AttributeError):
        raise ToolAuthError(f"Invalid UUID for '{field_name}': {raw!r}")


def _parse_str(
    raw: Any,
    field_name: str = "field",
    *,
    required: bool = False,
    max_length: int = 500,
) -> str | None:
    """Parse + sanitize a string arg. Truncates to max_length, rejects types."""
    if raw is None or raw == "":
        if required:
            raise ToolAuthError(f"Missing required field '{field_name}'")
        return None
    if not isinstance(raw, (str, int, float)):
        raise ToolAuthError(f"Invalid type for '{field_name}': expected string")
    s = str(raw).strip()
    if len(s) > max_length:
        s = s[:max_length]
    return s


async def _require_project_access(
    session: AsyncSession,
    project_id: uuid.UUID,
    user_id: str,
) -> None:
    """Verify the user owns, administers, or is a team-member of the project.

    Raises ToolAuthError if the project doesn't exist or the user has no
    access. Central choke-point for tool authorization - every project-scoped
    tool must call this before querying data. Mirrors the platform-wide
    :func:`app.dependencies.verify_project_access` rule (owner OR admin OR
    team-member) so the chat tools honour team membership exactly like every
    other module, while keeping the 404-style ToolAuthError posture instead of
    raising an HTTPException.
    """
    try:
        from app.modules.projects.repository import ProjectRepository
        from app.modules.teams.access import is_project_member
        from app.modules.users.repository import UserRepository

        proj_repo = ProjectRepository(session)
        project = await proj_repo.get_by_id(project_id)
        if project is None:
            raise ToolAuthError(f"Project {project_id} not found")

        # Admin bypass
        try:
            user_repo = UserRepository(session)
            user = await user_repo.get_by_id(user_id)
            if user and getattr(user, "role", "") == "admin":
                return
        except Exception:
            pass

        # Owner has full access.
        if str(project.owner_id) == str(user_id):
            return

        # Team-member check - any TeamMembership row for this project grants
        # access, identical to verify_project_access in app.dependencies.
        try:
            if await is_project_member(session, project_id, uuid.UUID(str(user_id))):
                return
        except (ValueError, TypeError):
            pass  # malformed user_id - fall through to access-denied

        raise ToolAuthError(f"Access denied to project {project_id}")
    except ToolAuthError:
        raise
    except Exception as exc:
        logger.warning("Project access check failed for %s: %s", project_id, exc)
        raise ToolAuthError(f"Authorization check failed: {exc}")


def _auth_error(msg: str) -> dict[str, Any]:
    """Build a standard error result for tool handlers."""
    return {
        "renderer": "error",
        "data": {"error": msg},
        "summary": f"Error: {msg}",
    }


# ── Write-tool RBAC: gate destructive tools behind manager+ ────────────────
#
# Reads (any authenticated user) vs. writes (manager+) follow the same
# convention as the rest of the platform - the global ``User.role`` enum
# (admin > manager > editor > viewer) determines what each user can do, and
# elevated project-team roles (``owner``, ``project_manager``) count as
# manager+ for *that specific project*. Anything else, the tool returns a
# friendly i18n-keyed error card so the floating chat panel can localize it.
#
# Project-existence check ALWAYS runs first so the role-denied response
# never leaks the existence of a project the user can't see (IDOR posture:
# 404 over 403 for cross-tenant access).

ToolPermission = Literal["read", "write"]


async def _user_is_manager_or_above(
    session: AsyncSession,
    user_id: str,
    project_id: uuid.UUID | None,
) -> bool:
    """True iff the user can perform write operations on ``project_id``.

    Resolution order:

    1. Global ``User.role`` ∈ {admin, manager} → always allowed (covers
       cross-project ops and the unscoped tools).
    2. Project owner → allowed for the specific project.
    3. Member of a team in this project with elevated role
       (``owner`` / ``project_manager``) → allowed.

    Returns False on lookup error (closed-fail; the dispatcher then emits a
    ``manager_permission_required`` error rather than calling the handler).
    """
    from app.core.permissions import Role, _resolve_role
    from app.modules.users.repository import UserRepository

    try:
        uid = uuid.UUID(str(user_id))
    except (TypeError, ValueError):
        return False

    # 1. Global role check - admin / manager bypass project scope.
    try:
        user_repo = UserRepository(session)
        user = await user_repo.get_by_id(uid)
        if user is not None:
            resolved = _resolve_role(getattr(user, "role", "") or "")
            if resolved in (Role.ADMIN, Role.MANAGER):
                return True
    except Exception:  # noqa: BLE001
        logger.exception("Role lookup failed in manager-check")

    if project_id is None:
        # No project context to fall back on; deny.
        return False

    # 2. Project owner.
    try:
        from app.modules.projects.repository import ProjectRepository

        proj_repo = ProjectRepository(session)
        project = await proj_repo.get_by_id(project_id)
        if project is not None and str(getattr(project, "owner_id", "")) == str(uid):
            return True
    except Exception:  # noqa: BLE001
        logger.exception("Project lookup failed in manager-check")

    # 3. Elevated team role in this project.
    try:
        from sqlalchemy import select as _select

        from app.modules.teams.models import Team, TeamMembership
        from app.modules.teams.schemas import ELEVATED_TEAM_ROLES

        stmt = (
            _select(TeamMembership.role)
            .join(Team, Team.id == TeamMembership.team_id)
            .where(Team.project_id == project_id, TeamMembership.user_id == uid)
        )
        for (role,) in (await session.execute(stmt)).all():
            if role in ELEVATED_TEAM_ROLES:
                return True
    except Exception:  # noqa: BLE001
        logger.exception("Team-role lookup failed in manager-check")

    return False


def _extract_project_id(tool_name: str, args: dict[str, Any]) -> uuid.UUID | None:
    """Best-effort: find the project this tool call targets, or None.

    ``compare_projects`` passes a list - we take the first parsable one so
    the manager check gates on at least one referenced project (matches the
    handler's "any accessible project" semantics).
    """
    raw = args.get("project_id")
    if raw is None and tool_name == "compare_projects":
        ids = args.get("project_ids") or []
        if isinstance(ids, list) and ids:
            raw = ids[0]
    if raw is None or raw == "":
        return None
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError, AttributeError):
        return None


async def check_tool_permission(
    session: AsyncSession,
    tool_name: str,
    args: dict[str, Any],
    user_id: str,
) -> None:
    """Enforce ``TOOL_PERMISSIONS`` before a handler runs.

    Raises:
        ToolPermissionDenied: write tool invoked by a user without
            manager+ rights on the referenced project. The dispatcher
            converts this into a friendly chat-message error card and an
            HTTP 403 on the SSE wire.

    Reads pass through unchanged - every read tool still gates IDOR via its
    handler's own ``_require_project_access`` call, which is what enforces
    the 404-over-403 IDOR posture for cross-tenant access. This function
    intentionally does NOT pre-check project existence: that's the
    handler's job, and double-checking would just slow the hot path.
    """
    permission = TOOL_PERMISSIONS.get(tool_name, "read")
    if permission != "write":
        return

    project_id = _extract_project_id(tool_name, args)
    is_manager = await _user_is_manager_or_above(session, user_id, project_id)
    if not is_manager:
        raise ToolPermissionDenied("chat.error.manager_required")


def manager_permission_error_result() -> dict[str, Any]:
    """Build the standard 'write tool denied - manager+ required' card.

    Carries a machine-readable ``i18n_key`` so the frontend can swap the
    English fallback for the user's locale.
    """
    return {
        "renderer": "error",
        "data": {
            "error": "manager_permission_required",
            "i18n_key": "chat.error.manager_required",
            "message": ("This action requires manager-or-higher permission on the referenced project."),
        },
        "summary": "Manager permission required",
    }


# ── Tool definitions (Anthropic function-calling format) ─────────────────────

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "get_all_projects",
        "description": "List the projects the user can open, newest first: name, code, status, region, currency and "
        "contract value. A null value has not been entered. Returns a page; when page.next_offset is set, call again "
        "with it as offset, or find a project by name or code with query.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Part of the project name or code (optional)."},
                "offset": {"type": "integer", "minimum": 0, "description": "Rows to skip; use page.next_offset."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            },
            "required": [],
        },
    },
    {
        "name": "get_project_summary",
        "description": "Get one project's status, phase, type, region, currency, budget, contract value and planned "
        "and actual dates. A null value has not been entered: say it is unknown.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "string",
                    "description": "UUID of the project",
                },
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "get_boq_items",
        "description": "Get Bill of Quantities rows (ordinal, description, unit, quantity, unit rate, total) and the "
        "totals with their currency. Without boq_id it covers every bill that makes up the project's current estimate; "
        "other_bills names the bills left out (older revisions, archived, alternatives). Returns a page: when "
        "page.next_offset is set, call again with it as offset, or narrow with query. The totals always cover the "
        "whole bills.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "string",
                    "description": "UUID of the project",
                },
                "boq_id": {"type": "string", "description": "UUID of one bill (optional)."},
                "query": {"type": "string", "description": "Words in the description, or a position number."},
                "offset": {"type": "integer", "minimum": 0, "description": "Rows to skip; use page.next_offset."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 500},
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "get_schedule",
        "description": "Get the activities of a project schedule: dates, durations, dependencies, progress, float and "
        "whether each is on the critical path, plus overall progress weighted by duration. Without schedule_id the "
        "newest schedule that is not archived is used; other_schedules names the others. is_critical null means the "
        "critical path has not been calculated, so it is unknown. Returns a page: when page.next_offset is set, call "
        "again with it as offset, or use the filters.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "string",
                    "description": "UUID of the project",
                },
                "schedule_id": {"type": "string", "description": "UUID of one schedule (optional)."},
                "query": {"type": "string", "description": "Words in the activity name, or a WBS code."},
                "status": {
                    "type": "string",
                    "enum": ["not_started", "in_progress", "completed", "delayed"],
                    "description": "Only activities in this status.",
                },
                "critical_only": {"type": "boolean", "description": "Only activities on the critical path."},
                "offset": {"type": "integer", "minimum": 0, "description": "Rows to skip; use page.next_offset."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 500},
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "get_validation_results",
        "description": "Get the project's 10 latest stored validation reports: rule set, status, score, passed, warning and "
        "error counts, and how many days old each is. It does not list single rule results and does not start a run.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "string",
                    "description": "UUID of the project",
                },
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "get_risk_register",
        "description": "Get the project's risks with probability, severity, cost and schedule impact, score, status, "
        "mitigation and owner, plus summary stats with the exposure per currency. A null value has not been entered. "
        "Returns a page: when page.next_offset is set, call again with it as offset.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "string",
                    "description": "UUID of the project",
                },
                "offset": {"type": "integer", "minimum": 0, "description": "Rows to skip; use page.next_offset."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "search_cwicr_database",
        "description": "Search the cost databases installed on this server in plain words. "
        "Returns cost items with id, code, description, unit, rate, currency and region, and the resource build-up "
        "of the best match. Cite the code of every rate you state, and pass an item's id as cost_item_id to "
        "propose_update_boq_position or propose_add_position_resources.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query (e.g. 'concrete wall', 'rebar', 'excavation')",
                },
                "region": {
                    "type": "string",
                    "description": "Optional region filter (e.g. 'DE_BERLIN', 'UK_GBP')",
                },
                "unit": {
                    "type": "string",
                    "description": "Unit of the line being priced (m2, m3, pcs); rows in that unit rank higher.",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_cost_model",
        "description": "Get direct cost, section subtotals, markups and grand total with their currency. Without boq_id "
        "it covers every bill that makes up the project's current estimate; other_bills names the bills left out. A "
        "section's subtotal includes its subsections, so do not add the levels up.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "string",
                    "description": "UUID of the project",
                },
                "boq_id": {"type": "string", "description": "UUID of one bill (optional)."},
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "compare_projects",
        "description": "Compare status, region, currency, budget, contract value and risk exposure (probability-weighted "
        "cost per currency, number of risks) of up to 20 projects. risk_exposure null means no risks are recorded; "
        "amounts in different currencies cannot be compared directly.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of project UUIDs to compare",
                },
            },
            "required": ["project_ids"],
        },
    },
    {
        "name": "run_validation",
        "description": "Get the 5 latest stored validation reports with their age. This does NOT start a new validation: a "
        "run stores a report, so a person starts it in the Validation module. Tell the user how old the report is.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "string",
                    "description": "UUID of the project",
                },
            },
            "required": ["project_id"],
        },
    },
    # Changes are not tools of this list. The ``propose_*`` tools come from
    # ``app.modules.erp_chat.actions.registry`` and store a proposal the person
    # applies; the chat service offers them next to these read tools.
    # ── Semantic memory tools (vector-backed) ─────────────────────────────
    #
    # These tools let the AI query the cross-module vector store via the
    # unified semantic search layer (``app.modules.search.service``).  Each
    # tool returns a structured list of hits the AI can quote / reason
    # about, and the chat panel renders them as compact result cards.
    {
        "name": "search_boq_positions",
        "description": (
            "Semantic search across BOQ positions - finds positions by meaning, "
            "not exact match.  Use for queries like 'concrete walls 240mm', "
            "'reinforcement Ø12 in slabs', 'waterproofing membrane'.  Optionally "
            "scope to a single project."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text search query"},
                "project_id": {"type": "string", "description": "Optional project UUID filter"},
                "limit": {"type": "integer", "description": "Max hits (1..50)", "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_documents",
        "description": (
            "Find project documents by name, description, category, tags, drawing "
            "number and discipline, e.g. 'foundation rebar layout'.  It does not "
            "read the text inside files: use ask_documents for that, and "
            "search_rfis or search_submittals for those records."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text search query"},
                "project_id": {"type": "string", "description": "Optional project UUID filter"},
                "limit": {"type": "integer", "description": "Max hits (1..50)", "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_tasks",
        "description": (
            "Semantic search across project tasks.  Use for queries like 'water "
            "leak in basement' or 'incomplete fire stopping'.  Punch list items "
            "are a separate list and are not searched."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text search query"},
                "project_id": {"type": "string", "description": "Optional project UUID filter"},
                "limit": {"type": "integer", "description": "Max hits (1..50)", "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_risks",
        "description": (
            "Semantic search across the risk register - including mitigation "
            "strategies and contingency plans.  KEY USE CASE: lessons-learned "
            "reuse across projects.  Query examples: 'soil instability south "
            "retaining wall', 'supplier bankruptcy concrete delivery'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text search query"},
                "project_id": {
                    "type": "string",
                    "description": (
                        "Optional project UUID filter.  Omit to search ACROSS all "
                        "projects - usually what you want for lessons learned."
                    ),
                },
                "limit": {"type": "integer", "description": "Max hits (1..50)", "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_bim_elements",
        "description": (
            "Semantic search across BIM elements (Walls, Columns, Doors, MEP "
            "fixtures, …) by name, type, category, discipline, storey and "
            "material.  Use for 'load-bearing concrete walls on level 02', "
            "'exterior glazing units', 'fire-rated doors in stair core'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text search query"},
                "project_id": {"type": "string", "description": "Optional project UUID filter"},
                "limit": {"type": "integer", "description": "Max hits (1..50)", "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_rfis",
        "description": (
            "Semantic search across RFIs (Requests for Information) - finds "
            "RFIs by meaning across subject, question and official response.  "
            "Use for 'structural rebar clash on level 2', 'delivery delay for "
            "curtain wall', 'fire rating query for partition'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text search query"},
                "project_id": {"type": "string", "description": "Optional project UUID filter"},
                "limit": {"type": "integer", "description": "Max hits (1..50)", "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_submittals",
        "description": (
            "Semantic search across submittals (shop drawings, product data, "
            "samples, certificates) by title, spec section and type.  Use for "
            "'concrete mix design', 'fire-rated door shop drawings', "
            "'waterproofing membrane product data'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text search query"},
                "project_id": {"type": "string", "description": "Optional project UUID filter"},
                "limit": {"type": "integer", "description": "Max hits (1..50)", "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_correspondence",
        "description": (
            "Semantic search across project correspondence (letters, emails, "
            "notices) by subject, direction, type and notes.  Use for 'notice "
            "of delay', 'claim for extension of time', 'instruction to proceed'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text search query"},
                "project_id": {"type": "string", "description": "Optional project UUID filter"},
                "limit": {"type": "integer", "description": "Max hits (1..50)", "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_anything",
        "description": (
            "Cross-collection semantic search - fans out to BOQ, documents, "
            "tasks, risks, BIM elements, RFIs, submittals and correspondence "
            "at once and merges the results.  Use this when the user asks an "
            "open-ended question and you don't know which module the answer "
            "lives in (e.g. 'tell me everything about the basement "
            "waterproofing scope')."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text search query"},
                "project_id": {"type": "string", "description": "Optional project UUID filter"},
                "types": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional whitelist of module short names: 'boq', "
                        "'documents', 'tasks', 'risks', 'bim', 'rfi', "
                        "'submittals', 'correspondence'.  Omit to search all "
                        "collections."
                    ),
                },
                "limit": {"type": "integer", "description": "Max final hits (1..50)", "default": 20},
            },
            "required": ["query"],
        },
    },
    {
        "name": "propose_ui_action",
        "description": (
            "Suggest one app action (from the ids listed in the request context) that does what the "
            "user asked, such as opening a page, starting a new estimate or switching the theme. "
            "Nothing runs: the user sees the suggestion with your confidence and confirms it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "action_id": {"type": "string", "description": "One of the listed action ids"},
                "confidence": {"type": "number", "description": "0..1, how sure you are this is what they meant"},
                "reason": {"type": "string", "description": "One short sentence why"},
            },
            "required": ["action_id", "confidence"],
        },
    },
]


# ── Tool handlers ────────────────────────────────────────────────────────────


async def handle_propose_ui_action(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Echo a validated action suggestion; the browser shows it and runs it only on the user's click."""
    from app.modules.erp_chat.schemas import _ACTION_ID

    action_id = str(args.get("action_id") or "").strip()
    if not _ACTION_ID.fullmatch(action_id):
        return {"renderer": "error", "data": None, "summary": "Unknown action id."}
    try:
        confidence = float(args.get("confidence", 0))
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = min(max(confidence, 0.0), 1.0)
    reason = " ".join(str(args.get("reason") or "").split())[:200]
    return {
        "renderer": "ui_action",
        "data": {"action_id": action_id, "confidence": round(confidence, 2), "reason": reason},
        "summary": f"Suggested app action {action_id}; it runs only when the user confirms it.",
    }


async def handle_get_all_projects(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """The projects the asking person owns, administers or is a team member of, one page at a time."""
    from app.modules.erp_chat.project_reads import list_visible_projects

    try:
        return await list_visible_projects(session, user_id, args)
    except Exception as exc:
        logger.exception("handle_get_all_projects failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}


async def handle_get_project_summary(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Get detailed summary for a single project."""
    try:
        pid = _parse_uuid(args.get("project_id"), "project_id")
        await _require_project_access(session, pid, user_id)
    except ToolAuthError as exc:
        return _auth_error(str(exc))
    try:
        from app.config import get_settings
        from app.modules.erp_chat.project_reads import decimal_text, text_or_none
        from app.modules.projects.service import ProjectService

        svc = ProjectService(session, get_settings())
        p = await svc.get_project(pid)
        return {
            "renderer": "project_summary",
            "data": {
                "id": str(p.id),
                "name": p.name,
                "status": p.status,
                "code": text_or_none(p.project_code),
                "region": text_or_none(p.region),
                "currency": text_or_none(p.currency),
                "contract_value": decimal_text(p.contract_value),
                "budget_estimate": decimal_text(p.budget_estimate),
                "phase": text_or_none(p.phase),
                "project_type": text_or_none(p.project_type),
                "planned_start_date": text_or_none(p.planned_start_date),
                "planned_end_date": text_or_none(p.planned_end_date),
                "actual_start_date": text_or_none(p.actual_start_date),
                "actual_end_date": text_or_none(p.actual_end_date),
                "description": text_or_none(p.description),
            },
            "summary": f"Project '{p.name}' ({p.status}). A field that is null has not been entered.",
        }
    except Exception as exc:
        logger.exception("handle_get_project_summary failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}


def _no_current_bill(renderer: str, bills: Any, currency: str | None, rows: str) -> dict[str, Any]:
    """The answer when no bill counts towards the estimate: name what there is instead of a zero total."""
    from app.modules.erp_chat.project_reads import others_note

    return {
        "renderer": renderer,
        "data": {rows: [], "boqs": [], "other_bills": bills.named_others(), "currency": currency, "grand_total": None},
        "summary": (
            "This project has no current bill of quantities." + others_note(bills)
            if bills.others
            else "No BOQs found for this project"
        ),
    }


async def handle_get_boq_items(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Positions and totals of the named bill, or of every bill that makes up the project's estimate."""
    try:
        from app.modules.boq.budget_basis import is_section_row
        from app.modules.boq.service import BOQService
        from app.modules.erp_chat import project_reads as reads

        try:
            pid = _parse_uuid(args.get("project_id"), "project_id")
            boq_id = _parse_uuid(args["boq_id"], "boq_id") if args.get("boq_id") else None
            await _require_project_access(session, pid, user_id)
            bills = await reads.select_bills(session, pid, boq_id)
        except (ToolAuthError, reads.NotInProjectError) as _te:
            return _auth_error(str(_te))
        currency = await reads.project_currency(session, pid)
        if not bills.current:
            return _no_current_bill("boq_table", bills, currency, "positions")

        query = (_parse_str(args.get("query"), "query", max_length=200) or "").casefold()
        offset = reads.int_arg(args.get("offset"), 0, 0, 1_000_000)
        limit = reads.int_arg(args.get("limit"), 500, 1, 2000)
        svc = BOQService(session)
        rows: list[dict[str, Any]] = []
        totals: list[dict[str, Any]] = []
        for bill in bills.current:
            full = await svc.get_boq_with_positions(bill.id)
            totals.append(
                {
                    "id": str(bill.id),
                    "name": bill.name,
                    "status": bill.status,
                    "position_count": full.position_count,
                    "direct_cost_total": str(full.direct_cost_total),
                    "markups_total": str(full.markups_total),
                    "grand_total": str(full.grand_total),
                }
            )
            for pos in full.positions:
                if query and query not in f"{pos.ordinal} {pos.description}".casefold():
                    continue
                section = is_section_row(pos)
                rows.append(
                    {
                        "id": str(pos.id),
                        "boq_id": str(bill.id),
                        "ordinal": pos.ordinal,
                        "description": pos.description or "",
                        "is_section": section,
                        "unit": reads.text_or_none(pos.unit),
                        "quantity": None if section else reads.decimal_text(pos.quantity),
                        "unit_rate": None if section else reads.decimal_text(pos.unit_rate),
                        "total": None if section else reads.decimal_text(pos.total),
                        # A line may be priced in another currency than the project's.
                        "currency": reads.text_or_none((pos.metadata or {}).get("currency")) or currency,
                        "source": pos.source,
                    }
                )

        shown = rows[offset : offset + limit]
        page = reads.page_info("positions", offset=offset, returned=len(shown), total=len(rows))
        count = sum(b["position_count"] for b in totals)
        grand_total = str(sum((Decimal(b["grand_total"]) for b in totals), Decimal(0)))
        only = bills.current[0] if len(bills.current) == 1 else None
        covered = f"BOQ {reads.names(bills.current)}" if only else f"{len(totals)} current BOQs"
        matching = f", {len(rows)} rows match '{query}'" if query else ""
        return {
            "renderer": "boq_table",
            "data": {
                "boq_id": str(only.id) if only else None,
                "boq_name": only.name if only else None,
                "boqs": totals,
                "other_bills": bills.named_others(),
                "currency": currency,
                "grand_total": grand_total,
                "position_count": count,
                "page": page,
                "positions": shown,
            },
            "summary": (
                f"{covered}: {count} positions, grand total {grand_total} {reads.currency_label(currency)}{matching}."
                + reads.others_note(bills)
                + reads.page_note(page)
            ),
        }
    except Exception as exc:
        logger.exception("handle_get_boq_items failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}


async def handle_get_schedule(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Activities, progress and critical path of the named schedule or the project's newest current one."""
    try:
        from app.modules.erp_chat import project_reads as reads
        from app.modules.schedule.service import ScheduleService

        svc = ScheduleService(session)
        try:
            pid = _parse_uuid(args.get("project_id"), "project_id")
            schedule_id = _parse_uuid(args["schedule_id"], "schedule_id") if args.get("schedule_id") else None
            await _require_project_access(session, pid, user_id)
            found = await reads.select_schedule(svc, pid, schedule_id)
        except (ToolAuthError, reads.NotInProjectError) as _te:
            return _auth_error(str(_te))
        others = found.named_others()
        schedule = found.chosen
        if schedule is None:
            return {
                "renderer": "schedule_gantt",
                "data": {"activities": [], "schedule_id": None, "other_schedules": others},
                "summary": (
                    f"This project has only archived schedules: {reads.names(found.others)}; "
                    "pass schedule_id to read one."
                    if others
                    else "No schedules found for this project"
                ),
            }

        gantt = await svc.get_gantt_data(schedule.id)
        everything = gantt.activities
        query = (_parse_str(args.get("query"), "query", max_length=200) or "").casefold()
        status = _parse_str(args.get("status"), "status", max_length=30)
        critical_only = args.get("critical_only") is True
        matching = [
            act
            for act in everything
            if (not query or query in f"{act.wbs_code} {act.name}".casefold())
            and (not status or act.status == status)
            and (not critical_only or act.is_critical)
        ]
        offset = reads.int_arg(args.get("offset"), 0, 0, 1_000_000)
        limit = reads.int_arg(args.get("limit"), 500, 1, 2000)
        shown = matching[offset : offset + limit]
        page = reads.page_info("activities", offset=offset, returned=len(shown), total=len(matching))
        calculated = any(act.is_critical is not None for act in everything)
        critical = sum(1 for act in everything if act.is_critical) if calculated else None
        progress = reads.overall_progress((act.progress_pct, act.duration_days) for act in everything)
        filtered = f" {len(matching)} match the filter." if len(matching) != len(everything) else ""
        return {
            "renderer": "schedule_gantt",
            "data": {
                "schedule_id": str(schedule.id),
                "schedule_name": schedule.name,
                "other_schedules": others,
                "summary": {
                    "total_activities": gantt.summary.total_activities,
                    "completed": gantt.summary.completed,
                    "in_progress": gantt.summary.in_progress,
                    "delayed": gantt.summary.delayed,
                    "not_started": gantt.summary.not_started,
                    "overall_progress": progress,
                    "critical_path_calculated": calculated,
                    "critical_activities": critical,
                },
                "page": page,
                "activities": [
                    {
                        "id": str(act.id),
                        "name": act.name,
                        "wbs_code": act.wbs_code,
                        "start_date": reads.text_or_none(act.start_date),
                        "end_date": reads.text_or_none(act.end_date),
                        "duration_days": act.duration_days,
                        "progress": act.progress_pct,
                        "status": act.status,
                        "is_critical": act.is_critical,
                        "total_float": act.total_float,
                        "dependencies": act.dependencies,
                    }
                    for act in shown
                ],
            },
            "summary": (
                f"Schedule '{schedule.name}': {len(everything)} activities, "
                + (f"{progress} % complete, " if progress is not None else "overall progress unknown, ")
                + (
                    f"{critical} on the critical path."
                    if calculated
                    else "critical path not calculated, so which activities are critical is unknown."
                )
                + filtered
                + (f" Other schedules: {reads.names(found.others)}; pass schedule_id to read one." if others else "")
                + reads.page_note(page)
            ),
        }
    except Exception as exc:
        logger.exception("handle_get_schedule failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}


async def _stored_reports(session: AsyncSession, args: dict[str, Any], user_id: str, limit: int) -> dict[str, Any]:
    from app.modules.erp_chat.project_reads import stored_validation_reports

    try:
        pid = _parse_uuid(args.get("project_id"), "project_id")
        await _require_project_access(session, pid, user_id)
    except ToolAuthError as exc:
        return _auth_error(str(exc))
    try:
        return await stored_validation_reports(session, pid, limit)
    except Exception as exc:
        logger.exception("Reading the stored validation reports failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}


async def handle_get_validation_results(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """The project's stored validation reports, newest first."""
    return await _stored_reports(session, args, user_id, 10)


async def handle_get_risk_register(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Get risk register with summary for a project."""
    try:
        from app.modules.erp_chat import project_reads as reads
        from app.modules.risk.service import RiskService

        try:
            pid = _parse_uuid(args.get("project_id"), "project_id")
            await _require_project_access(session, pid, user_id)
        except ToolAuthError as _te:
            return _auth_error(str(_te))
        offset = reads.int_arg(args.get("offset"), 0, 0, 1_000_000)
        limit = reads.int_arg(args.get("limit"), 50, 1, 200)
        svc = RiskService(session)
        risks, total = await svc.list_risks(pid, offset=offset, limit=limit)
        stats = await svc.get_summary(pid)
        if len([c for c in stats["exposure_by_currency"] if c]) > 1:
            # The service answers "0" here because amounts in several currencies have no sum.
            stats = {**stats, "total_exposure": None}
        if not total:
            stats = {**stats, "total_exposure": None, "avg_risk_score": None}
        page = reads.page_info("risks", offset=offset, returned=len(risks), total=total)
        return {
            "renderer": "risk_register",
            "data": {
                "risks": [
                    {
                        "id": str(r.id),
                        "code": r.code,
                        "title": r.title,
                        "category": r.category,
                        "probability": reads.number_or_none(r.probability),
                        "impact_severity": r.impact_severity,
                        # The column holds 0 until somebody enters a cost.
                        "impact_cost": reads.decimal_text(r.impact_cost)
                        if reads.number_or_none(r.impact_cost)
                        else None,
                        "currency": reads.text_or_none(r.currency),
                        "impact_schedule_days": r.impact_schedule_days or None,
                        "risk_score": reads.number_or_none(r.risk_score),
                        "risk_tier": r.risk_tier,
                        "status": r.status,
                        "mitigation_strategy": reads.text_or_none(r.mitigation_strategy),
                        "owner_name": reads.text_or_none(r.owner_name),
                    }
                    for r in risks
                ],
                "total": total,
                "page": page,
                "summary": stats,
            },
            "summary": f"{total} risks found." + reads.page_note(page),
        }
    except Exception as exc:
        logger.exception("handle_get_risk_register failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}


async def handle_search_cwicr_database(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Cost database rows for a plain-language query, with currency, region, source link and build-up."""
    from app.modules.erp_chat.rates import find_rates, rate_citation, rate_result

    try:
        query = _parse_str(args.get("query"), "query", required=True, max_length=300) or ""
        region = _parse_str(args.get("region"), "region", max_length=50) or None
        unit = _parse_str(args.get("unit"), "unit", max_length=20) or None
        async with session.begin_nested():
            items = await find_rates(session, user_id, query, region=region, unit=unit)
            elsewhere = not items and region is not None
            if elsewhere:
                # A project region ("DACH") is not always a price base: say so rather than answer "nothing".
                items = await find_rates(session, user_id, query, unit=unit)
    except Exception as exc:
        logger.exception("handle_search_cwicr_database failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}
    where = f" in {region}" if region else ""
    if elsewhere and items:
        where = f", none of them in {region}: the region of each rate is given"
    return {
        "renderer": "cost_items_table",
        "data": {
            # The build-up of the best match only: enough to propose its resources, small enough to read.
            "items": [rate_result(item, with_resources=n == 0) for n, item in enumerate(items)],
            "total": len(items),
            "query": query,
            "region": region,
            "citations": [rate_citation(item) for item in items[:8]],
        },
        "summary": f"{len(items)} cost items found for '{query}'{where}",
    }


async def handle_get_cost_model(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Direct cost, sections, markups and total of the named bill or of every current bill."""
    try:
        from app.modules.boq.service import BOQService
        from app.modules.erp_chat import project_reads as reads

        try:
            pid = _parse_uuid(args.get("project_id"), "project_id")
            boq_id = _parse_uuid(args["boq_id"], "boq_id") if args.get("boq_id") else None
            await _require_project_access(session, pid, user_id)
            bills = await reads.select_bills(session, pid, boq_id)
        except (ToolAuthError, reads.NotInProjectError) as _te:
            return _auth_error(str(_te))
        currency = await reads.project_currency(session, pid)
        if not bills.current:
            return _no_current_bill("cost_model", bills, currency, "sections")

        svc = BOQService(session)
        totals: list[dict[str, Any]] = []
        sections: list[dict[str, Any]] = []
        markups: list[dict[str, Any]] = []
        for bill in bills.current:
            full = await svc.get_boq_structured(bill.id)
            totals.append(
                {
                    "id": str(bill.id),
                    "name": bill.name,
                    "status": bill.status,
                    "direct_cost": str(full.direct_cost),
                    "net_total": str(full.net_total),
                    "grand_total": str(full.grand_total),
                }
            )
            sections += [
                {
                    "boq_name": bill.name,
                    "ordinal": sec.ordinal,
                    "title": sec.description or sec.ordinal,
                    "level": sec.level,
                    "id": str(sec.id),
                    "parent_id": str(sec.parent_id) if sec.parent_id else None,
                    "subtotal": str(sec.subtotal),
                    "position_count": len(sec.positions),
                }
                for sec in full.sections
            ]
            markups += [
                {
                    "boq_name": bill.name,
                    "name": m.name,
                    "category": m.category,
                    "type": m.markup_type,
                    # Only a percentage line has a rate; the others store 0 there.
                    "percentage": m.percentage if m.markup_type == "percentage" else None,
                    "amount": str(m.amount),
                }
                for m in full.markups
                if m.is_active
            ]

        def total(key: str) -> str:
            return str(sum((Decimal(b[key]) for b in totals), Decimal(0)))

        only = bills.current[0] if len(bills.current) == 1 else None
        covered = f"BOQ {reads.names(bills.current)}" if only else f"{len(totals)} current BOQs"
        direct, grand = total("direct_cost"), total("grand_total")
        return {
            "renderer": "cost_model",
            "data": {
                "boq_id": str(only.id) if only else None,
                "boq_name": only.name if only else None,
                "boqs": totals,
                "other_bills": bills.named_others(),
                "currency": currency,
                "direct_cost": direct,
                "net_total": total("net_total"),
                "grand_total": grand,
                "sections": sections,
                "markups": markups,
            },
            "summary": (
                f"Cost model of {covered}: direct cost {direct}, grand total {grand} {reads.currency_label(currency)}."
                + reads.others_note(bills)
            ),
        }
    except Exception as exc:
        logger.exception("handle_get_cost_model failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}


async def handle_compare_projects(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Compare key metrics across multiple projects."""
    try:
        from app.config import get_settings
        from app.modules.erp_chat.project_reads import decimal_text, risk_exposure, text_or_none
        from app.modules.projects.service import ProjectService

        raw_ids = args.get("project_ids") or []
        if not isinstance(raw_ids, list) or not raw_ids:
            return _auth_error("project_ids must be a non-empty list")
        if len(raw_ids) > 20:
            return _auth_error("Cannot compare more than 20 projects at once")

        # Parse + authorize every ID before doing any work
        project_ids: list[uuid.UUID] = []
        for raw in raw_ids:
            try:
                pid = _parse_uuid(raw, "project_id")
                await _require_project_access(session, pid, user_id)
                project_ids.append(pid)
            except ToolAuthError as _te:
                # Skip IDs the user can't access; do not expose the reason
                logger.info("compare_projects: skipping %r (%s)", raw, _te)

        if not project_ids:
            return _auth_error("No accessible projects found in project_ids")

        svc = ProjectService(session, get_settings())
        comparisons: list[dict[str, Any]] = []
        for pid in project_ids:
            try:
                # Its own savepoint, so one unreadable project does not spoil the others.
                async with session.begin_nested():
                    p = await svc.get_project(pid)
                    comparisons.append(
                        {
                            "id": str(p.id),
                            "name": p.name,
                            "code": text_or_none(p.project_code),
                            "status": p.status,
                            "contract_value": decimal_text(p.contract_value),
                            "budget_estimate": decimal_text(p.budget_estimate),
                            "region": text_or_none(p.region),
                            "currency": text_or_none(p.currency),
                            "risk_exposure": await risk_exposure(session, pid),
                        }
                    )
            except Exception:
                logger.warning("compare_projects: project %s could not be read", pid, exc_info=True)
                comparisons.append({"id": str(pid), "error": "Project could not be read"})

        skipped = len(raw_ids) - len(project_ids)
        return {
            "renderer": "project_comparison",
            "data": {"projects": comparisons, "not_accessible": skipped},
            "summary": f"Compared {len(comparisons)} projects."
            + (f" {skipped} of the ids given were not found or are not accessible." if skipped else ""),
        }
    except Exception as exc:
        logger.exception("handle_compare_projects failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}


async def handle_run_validation(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """The latest stored reports and their age. A run stores a report, so a person starts it."""
    return await _stored_reports(session, args, user_id, 5)


# ── Semantic memory tool handlers ────────────────────────────────────────


def _bim_region(args: dict[str, Any]) -> Any:
    """The turn's region when it is a set of model elements, else ``None``."""
    from app.modules.erp_chat.regions import region_for

    raw = args.get("_region")
    return region_for(raw, "bim", raw.get("doc_id")) if isinstance(raw, dict) else None


async def _region_element_hits(
    session: AsyncSession | None, user_id: str | None, region: Any, query: str, limit: int
) -> tuple[list[dict[str, Any]], int] | None:
    from app.modules.erp_chat.regions import search_region_elements

    if session is None or user_id is None:
        return None
    return await search_region_elements(session, user_id, region, query, limit=limit)


async def _generic_collection_search(
    args: dict[str, Any],
    *,
    short_type: str,
    summary_label: str,
    session: AsyncSession | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Shared implementation for the per-module search tools.

    Forwards to the unified search service with a single ``types`` filter
    so the AI can scope to BOQ / documents / tasks / risks / BIM in one
    call.  Returns a renderer hint the chat UI can use to display the
    matching cards.

    Access scoping mirrors the REST ``/search`` endpoint:

    * When the AI supplies a ``project_id`` we run ``_require_project_access``
      first, so a caller cannot enumerate a project they do not own by
      guessing its UUID (the unified service trusts a supplied project_id
      and skips its own fence - that trust only holds once we have verified
      access here).
    * When no ``project_id`` is given we thread ``user_id`` through so the
      service fences the cross-project search to the projects the caller may
      read. Without it the service would treat the caller as unrestricted
      (admin bypass) and leak hits from other tenants.
    """
    from app.modules.search.service import unified_search_service

    query = _parse_str(args.get("query"), "query", required=True, max_length=500) or ""
    project_id = args.get("project_id")
    if isinstance(project_id, str) and not project_id.strip():
        project_id = None
    limit_raw = args.get("limit", 10)
    try:
        limit = max(1, min(int(limit_raw), 50))
    except (TypeError, ValueError):
        limit = 10

    project_filter = project_id if isinstance(project_id, str) else None
    if project_filter and session is not None and user_id is not None:
        try:
            await _require_project_access(session, _parse_uuid(project_filter, "project_id"), user_id)
        except ToolAuthError as exc:
            # 404 posture - never confirm the project exists to a caller
            # who cannot see it; just return an empty, denied result.
            return _auth_error(str(exc))

    region = _bim_region(args) if short_type == "bim" else None
    if region is not None:
        found = await _region_element_hits(session, user_id, region, query, limit)
        if found is None:
            return _auth_error("Model not found")
        region_hits, matched = found
        return {
            "renderer": "semantic_search",
            "data": {
                "query": query,
                "type": short_type,
                "hits": region_hits,
                "total": matched,
                "facets": {"oe_bim_elements": matched},
                "in_region": True,
            },
            "summary": f"{summary_label}: {matched} match(es) for '{query}' inside the selected region",
        }

    response = await unified_search_service(
        query=query,
        user_id=user_id,
        types=[short_type],
        project_id=project_filter,
        limit_per_collection=limit,
        final_limit=limit,
    )
    hits_payload = [
        {
            "id": hit.id,
            "title": hit.title,
            "snippet": hit.snippet,
            "score": hit.score,
            "module": hit.module,
            "collection": hit.collection,
            "project_id": hit.project_id,
            "payload": hit.payload,
        }
        for hit in response.hits
    ]
    return {
        "renderer": "semantic_search",
        "data": {
            "query": query,
            "type": short_type,
            "hits": hits_payload,
            "total": response.total,
            "facets": response.facets,
        },
        "summary": (
            f"{summary_label}: {response.total} match(es) for '{query}'"
            if response.total
            else f"{summary_label}: no matches for '{query}'"
        ),
    }


async def handle_search_boq_positions(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    return await _generic_collection_search(
        args, short_type="boq", summary_label="BOQ search", session=session, user_id=user_id
    )


async def handle_search_documents(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    return await _generic_collection_search(
        args, short_type="documents", summary_label="Documents search", session=session, user_id=user_id
    )


async def handle_search_tasks(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    return await _generic_collection_search(
        args, short_type="tasks", summary_label="Tasks search", session=session, user_id=user_id
    )


async def handle_search_risks(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    return await _generic_collection_search(
        args, short_type="risks", summary_label="Risks search", session=session, user_id=user_id
    )


async def handle_search_bim_elements(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    return await _generic_collection_search(
        args, short_type="bim", summary_label="BIM elements search", session=session, user_id=user_id
    )


async def handle_search_rfis(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    return await _generic_collection_search(
        args, short_type="rfi", summary_label="RFI search", session=session, user_id=user_id
    )


async def handle_search_submittals(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    return await _generic_collection_search(
        args, short_type="submittals", summary_label="Submittals search", session=session, user_id=user_id
    )


async def handle_search_correspondence(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    return await _generic_collection_search(
        args, short_type="correspondence", summary_label="Correspondence search", session=session, user_id=user_id
    )


async def handle_search_anything(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Cross-collection unified search.

    Same access scoping as the per-module search tools: a supplied
    ``project_id`` is verified via ``_require_project_access`` (the service
    trusts it once authorised), and ``user_id`` is threaded through so an
    unscoped search is fenced to the caller's accessible projects.
    """
    from app.modules.search.service import unified_search_service

    query = _parse_str(args.get("query"), "query", required=True, max_length=500) or ""
    project_id = args.get("project_id")
    if isinstance(project_id, str) and not project_id.strip():
        project_id = None
    types_raw = args.get("types") or []
    types = [str(t) for t in types_raw if isinstance(t, str)] if isinstance(types_raw, list) else None
    limit_raw = args.get("limit", 20)
    try:
        limit = max(1, min(int(limit_raw), 50))
    except (TypeError, ValueError):
        limit = 20

    project_filter = project_id if isinstance(project_id, str) else None
    if project_filter:
        try:
            await _require_project_access(session, _parse_uuid(project_filter, "project_id"), user_id)
        except ToolAuthError as exc:
            return _auth_error(str(exc))

    response = await unified_search_service(
        query=query,
        user_id=user_id,
        types=types,
        project_id=project_filter,
        limit_per_collection=10,
        final_limit=limit,
    )
    hits_payload = [
        {
            "id": hit.id,
            "title": hit.title,
            "snippet": hit.snippet,
            "score": hit.score,
            "module": hit.module,
            "collection": hit.collection,
            "project_id": hit.project_id,
            "payload": hit.payload,
        }
        for hit in response.hits
    ]
    total, facets = response.total, dict(response.facets)
    region = _bim_region(args)
    if region is not None and (types is None or not types or "bim" in types or "oe_bim_elements" in types):
        # Model elements come from the person's region only; the other collections hold no elements.
        outside = sum(1 for h in hits_payload if h["collection"] == "oe_bim_elements")
        hits_payload = [h for h in hits_payload if h["collection"] != "oe_bim_elements"]
        inside, matched = await _region_element_hits(session, user_id, region, query, limit) or ([], 0)
        hits_payload = [*inside, *hits_payload][:limit]
        total = max(total + matched - max(facets.get("oe_bim_elements", 0), outside), len(hits_payload))
        facets["oe_bim_elements"] = matched
    return {
        "renderer": "semantic_search",
        "data": {
            "query": query,
            "type": "all",
            "hits": hits_payload,
            "total": total,
            "facets": facets,
        },
        "summary": (
            f"Unified search: {total} hit(s) across {sum(1 for v in facets.values() if v > 0)} module(s) for '{query}'"
            if total
            else f"Unified search: no matches for '{query}'"
        ),
    }


# ── Tool handler dispatch map ────────────────────────────────────────────────


# Permission classifier - keep in sync with TOOL_HANDLER_MAP below.
# Every handler here reads: all ``get_*`` / ``search_*`` / ``compare_projects``
# / ``run_validation`` (the latter returns the stored reports and starts no
# run, because a run writes a report).
#
# Changes are the ``propose_*`` tools of ``app.modules.erp_chat.actions``. They
# are not in this map and never meet the manager gate: a proposal writes
# nothing but a pending card, and the change happens when a person clicks
# Apply, under the record's own REST gates evaluated for that person. The
# assistant never has more rights than the person who clicks Apply; apply
# re-runs the REST gates.
#
# ``write`` stays as the fail-closed class for a handler that would write
# directly. None should exist (CLAUDE.md constraint 6): add an ActionSpec
# instead. A new handler left out of this map defaults to ``read``.
TOOL_PERMISSIONS: dict[str, ToolPermission] = {
    "get_all_projects": "read",
    "get_project_summary": "read",
    "get_boq_items": "read",
    "get_schedule": "read",
    "get_validation_results": "read",
    "get_risk_register": "read",
    "search_cwicr_database": "read",
    "get_cost_model": "read",
    "compare_projects": "read",
    "run_validation": "read",
    "search_boq_positions": "read",
    "search_documents": "read",
    "search_tasks": "read",
    "search_risks": "read",
    "search_bim_elements": "read",
    "search_rfis": "read",
    "search_submittals": "read",
    "search_correspondence": "read",
    "search_anything": "read",
    "propose_ui_action": "read",
}


TOOL_HANDLER_MAP: dict[str, Any] = {
    "get_all_projects": handle_get_all_projects,
    "get_project_summary": handle_get_project_summary,
    "get_boq_items": handle_get_boq_items,
    "get_schedule": handle_get_schedule,
    "get_validation_results": handle_get_validation_results,
    "get_risk_register": handle_get_risk_register,
    "search_cwicr_database": handle_search_cwicr_database,
    "get_cost_model": handle_get_cost_model,
    "compare_projects": handle_compare_projects,
    "run_validation": handle_run_validation,
    "search_boq_positions": handle_search_boq_positions,
    "search_documents": handle_search_documents,
    "search_tasks": handle_search_tasks,
    "search_risks": handle_search_risks,
    "search_bim_elements": handle_search_bim_elements,
    "search_rfis": handle_search_rfis,
    "search_submittals": handle_search_submittals,
    "search_correspondence": handle_search_correspondence,
    "search_anything": handle_search_anything,
    "propose_ui_action": handle_propose_ui_action,
}


# Document-chat read tools (grounded answers, bid gaps, quantity explanations) join the same maps.
from app.modules.erp_chat.document_tools import (  # noqa: E402
    DOCUMENT_TOOL_DEFINITIONS,
    DOCUMENT_TOOL_HANDLERS,
    DOCUMENT_TOOL_PERMISSIONS,
)

TOOL_DEFINITIONS.extend(DOCUMENT_TOOL_DEFINITIONS)
TOOL_HANDLER_MAP.update(DOCUMENT_TOOL_HANDLERS)
TOOL_PERMISSIONS.update(DOCUMENT_TOOL_PERMISSIONS)  # type: ignore[arg-type]

# Drawing tools (highlight DWG objects, read a selected region) are read only too.
from app.modules.erp_chat.drawing_tools import DRAWING_TOOL_DEFINITIONS, DRAWING_TOOL_HANDLERS  # noqa: E402

TOOL_DEFINITIONS.extend(DRAWING_TOOL_DEFINITIONS)
TOOL_HANDLER_MAP.update(DRAWING_TOOL_HANDLERS)
TOOL_PERMISSIONS.update(dict.fromkeys(DRAWING_TOOL_HANDLERS, "read"))  # type: ignore[arg-type]
