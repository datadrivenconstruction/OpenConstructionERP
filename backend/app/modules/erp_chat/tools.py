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
        "description": "List all projects with their names, codes, status, and basic info.",
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "name": "get_project_summary",
        "description": "Get detailed summary for a single project including budget, schedule dates, status, and contract value.",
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
        "description": "Get Bill of Quantities items/positions for a project. Returns position descriptions, quantities, unit rates, totals.",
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
        "name": "get_schedule",
        "description": "Get schedule/Gantt data for a project including activities, durations, dependencies, and progress.",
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
        "name": "get_validation_results",
        "description": "Get validation reports for a project - compliance scores, passed/warning/error rule results.",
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
        "description": "Get risk register for a project - risk items with probability, impact, score, mitigation, and summary stats.",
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
        "name": "search_cwicr_database",
        "description": "Search the CWICR construction cost database (55,000+ items across 48 regions) in plain words. "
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
        "description": "Get cost model/summary for a project - direct cost, markups, grand total from the first BOQ.",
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
        "name": "compare_projects",
        "description": "Compare key metrics (budget, contract value, status, risk exposure) across multiple projects.",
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
        "description": "Trigger a validation run for a project and return the results.",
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
                "limit": {"type": "integer", "description": "Max hits (1..20)", "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_documents",
        "description": (
            "Semantic search across project documents (drawings, specs, RFIs, "
            "submittals).  Use for queries like 'foundation rebar layout', "
            "'fire rating spec for partition walls', 'RFI about delivery delay'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text search query"},
                "project_id": {"type": "string", "description": "Optional project UUID filter"},
                "limit": {"type": "integer", "description": "Max hits (1..20)", "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_tasks",
        "description": (
            "Semantic search across project tasks / issues / defects.  Use for "
            "queries like 'water leak in basement', 'incomplete fire stopping', "
            "'open punch list items about doors'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text search query"},
                "project_id": {"type": "string", "description": "Optional project UUID filter"},
                "limit": {"type": "integer", "description": "Max hits (1..20)", "default": 10},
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
                "limit": {"type": "integer", "description": "Max hits (1..20)", "default": 10},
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
                "limit": {"type": "integer", "description": "Max hits (1..20)", "default": 10},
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
                "limit": {"type": "integer", "description": "Max hits (1..20)", "default": 10},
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
                "limit": {"type": "integer", "description": "Max hits (1..20)", "default": 10},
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
                "limit": {"type": "integer", "description": "Max hits (1..20)", "default": 10},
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
                        "'documents', 'tasks', 'risks', 'bim'.  Omit to search "
                        "all collections."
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
    """List all projects visible to the current user.

    SECURITY: scope the listing to the *caller*. Previously this passed
    ``is_admin=True`` unconditionally, which made ``list_for_user`` drop the
    owner/member WHERE clause and leak every tenant project to any chat user.
    We now resolve the caller's real global role (same lookup as
    ``_require_project_access``) and pass their own id as ``owner_id`` so a
    non-admin only sees projects they own or are a team member of.
    """
    try:
        from app.config import get_settings
        from app.modules.projects.service import ProjectService
        from app.modules.users.repository import UserRepository

        # Resolve the caller's real admin status; never trust a hardcoded flag.
        is_admin = False
        owner_uuid: uuid.UUID | None = None
        try:
            owner_uuid = uuid.UUID(str(user_id))
        except (TypeError, ValueError):
            owner_uuid = None
        try:
            user = await UserRepository(session).get_by_id(owner_uuid) if owner_uuid else None
            is_admin = bool(user and getattr(user, "role", "") == "admin")
        except Exception:  # noqa: BLE001
            logger.exception("Role lookup failed in handle_get_all_projects")
            is_admin = False

        svc = ProjectService(session, get_settings())
        projects, total = await svc.list_projects(
            owner_id=owner_uuid,  # type: ignore[arg-type]
            is_admin=is_admin,
            limit=50,
        )
        return {
            "renderer": "projects_grid",
            "data": {
                "projects": [
                    {
                        "id": str(p.id),
                        "name": p.name,
                        "code": getattr(p, "project_code", ""),
                        "status": p.status,
                        "region": getattr(p, "region", ""),
                        "currency": getattr(p, "currency", "") or "",
                        "contract_value": float(getattr(p, "contract_value", 0) or 0),
                    }
                    for p in projects
                ],
                "total": total,
            },
            "summary": f"{total} projects found",
        }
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
        from app.modules.projects.service import ProjectService

        svc = ProjectService(session, get_settings())
        p = await svc.get_project(pid)
        return {
            "renderer": "project_summary",
            "data": {
                "id": str(p.id),
                "name": p.name,
                "code": getattr(p, "project_code", ""),
                "status": p.status,
                "region": getattr(p, "region", ""),
                "currency": getattr(p, "currency", "") or "",
                "contract_value": float(getattr(p, "contract_value", 0) or 0),
                "budget_estimate": float(getattr(p, "budget_estimate", 0) or 0),
                "phase": getattr(p, "phase", ""),
                "project_type": getattr(p, "project_type", ""),
                "planned_start_date": str(getattr(p, "planned_start_date", "") or ""),
                "planned_end_date": str(getattr(p, "planned_end_date", "") or ""),
                "actual_start_date": str(getattr(p, "actual_start_date", "") or ""),
                "actual_end_date": str(getattr(p, "actual_end_date", "") or ""),
                "description": getattr(p, "description", "") or "",
            },
            "summary": f"Project '{p.name}' ({p.status})",
        }
    except Exception as exc:
        logger.exception("handle_get_project_summary failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}


async def handle_get_boq_items(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Get BOQ positions for a project's first BOQ."""
    try:
        from app.modules.boq.service import BOQService

        try:
            pid = _parse_uuid(args.get("project_id"), "project_id")
            await _require_project_access(session, pid, user_id)
        except ToolAuthError as _te:
            return _auth_error(str(_te))
        svc = BOQService(session)
        boqs, total_boqs = await svc.list_boqs_for_project(pid, limit=5)
        if not boqs:
            return {
                "renderer": "boq_table",
                "data": {"positions": [], "boq_name": None},
                "summary": "No BOQs found for this project",
            }

        boq = boqs[0]
        boq_data = await svc.get_boq_with_positions(boq.id)
        positions = []
        for pos in boq_data.positions:
            positions.append(
                {
                    "id": str(pos.id),
                    "ordinal": pos.ordinal,
                    "description": pos.description or "",
                    "unit": pos.unit or "",
                    "quantity": float(pos.quantity or 0),
                    "unit_rate": float(pos.unit_rate or 0),
                    "total": float(pos.total or 0),
                    "source": getattr(pos, "source", ""),
                }
            )

        return {
            "renderer": "boq_table",
            "data": {
                "boq_id": str(boq.id),
                "boq_name": boq.name,
                "positions": positions,
                "position_count": len(positions),
                "grand_total": float(boq_data.grand_total or 0),
            },
            "summary": (f"BOQ '{boq.name}': {len(positions)} positions, grand total {boq_data.grand_total}"),
        }
    except Exception as exc:
        logger.exception("handle_get_boq_items failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}


async def handle_get_schedule(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Get schedule/Gantt data for a project."""
    try:
        from app.modules.schedule.service import ScheduleService

        try:
            pid = _parse_uuid(args.get("project_id"), "project_id")
            await _require_project_access(session, pid, user_id)
        except ToolAuthError as _te:
            return _auth_error(str(_te))
        svc = ScheduleService(session)
        schedules, total = await svc.list_schedules_for_project(pid, limit=5)
        if not schedules:
            return {
                "renderer": "schedule_gantt",
                "data": {"activities": []},
                "summary": "No schedules found for this project",
            }

        schedule = schedules[0]
        gantt = await svc.get_gantt_data(schedule.id)

        activities = []
        for act in gantt.activities:
            activities.append(
                {
                    "id": str(act.id),
                    "name": act.name,
                    "wbs_code": act.wbs_code,
                    "start_date": str(act.start_date) if act.start_date else "",
                    "end_date": str(act.end_date) if act.end_date else "",
                    "duration_days": act.duration_days,
                    "progress": act.progress_pct,
                    "status": act.status,
                    # Always False: GanttActivity carries no critical-path flag,
                    # because get_gantt_data never projects Activity.is_critical
                    # into the schema. The card cannot mark a critical activity
                    # until the schema carries the flag.
                    "is_critical": getattr(act, "is_critical", False),
                }
            )

        summary_data = gantt.summary
        return {
            "renderer": "schedule_gantt",
            "data": {
                "schedule_id": str(schedule.id),
                "schedule_name": schedule.name,
                "activities": activities,
                "summary": {
                    "total_activities": getattr(summary_data, "total_activities", len(activities)),
                    "completed": getattr(summary_data, "completed", 0),
                    "in_progress": getattr(summary_data, "in_progress", 0),
                    "overall_progress": getattr(summary_data, "overall_progress", 0),
                },
            },
            "summary": (f"Schedule '{schedule.name}': {len(activities)} activities"),
        }
    except Exception as exc:
        logger.exception("handle_get_schedule failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}


async def handle_get_validation_results(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Get validation reports for a project."""
    try:
        from app.modules.validation.repository import ValidationReportRepository

        try:
            pid = _parse_uuid(args.get("project_id"), "project_id")
            await _require_project_access(session, pid, user_id)
        except ToolAuthError as _te:
            return _auth_error(str(_te))
        repo = ValidationReportRepository(session)
        reports = await repo.list_for_project(pid, limit=10)
        if not reports:
            return {
                "renderer": "validation_dashboard",
                "data": {"reports": []},
                "summary": "No validation reports found for this project",
            }

        total = await repo.count_for_project(pid)
        report_list = []
        for r in reports:
            report_list.append(
                {
                    "id": str(r.id),
                    "target_type": r.target_type,
                    "target_id": r.target_id,
                    "rule_set": r.rule_set,
                    "status": r.status,
                    "score": str(r.score) if r.score else None,
                    "total_rules": getattr(r, "total_rules", 0),
                    "passed_count": getattr(r, "passed_count", 0),
                    "warning_count": getattr(r, "warning_count", 0),
                    "error_count": getattr(r, "error_count", 0),
                    "created_at": str(r.created_at),
                }
            )

        return {
            "renderer": "validation_dashboard",
            "data": {"reports": report_list, "total": total},
            "summary": f"{total} validation report(s) found"
            + (f", the latest {len(report_list)} listed" if total > len(report_list) else ""),
        }
    except Exception as exc:
        logger.exception("handle_get_validation_results failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}


async def handle_get_risk_register(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Get risk register with summary for a project."""
    try:
        from app.modules.risk.service import RiskService

        try:
            pid = _parse_uuid(args.get("project_id"), "project_id")
            await _require_project_access(session, pid, user_id)
        except ToolAuthError as _te:
            return _auth_error(str(_te))
        svc = RiskService(session)
        risks, total = await svc.list_risks(pid, limit=50)
        summary_data = await svc.get_summary(pid)

        risk_list = []
        for r in risks:
            risk_list.append(
                {
                    "id": str(r.id),
                    "code": r.code,
                    "title": r.title,
                    "category": r.category,
                    "probability": float(r.probability) if r.probability else 0,
                    "impact_severity": r.impact_severity,
                    "risk_score": float(r.risk_score) if r.risk_score else 0,
                    "risk_tier": getattr(r, "risk_tier", ""),
                    "status": r.status,
                    "mitigation_strategy": r.mitigation_strategy or "",
                    "owner_name": getattr(r, "owner_name", ""),
                }
            )

        return {
            "renderer": "risk_register",
            "data": {
                "risks": risk_list,
                "total": total,
                "summary": summary_data,
            },
            "summary": f"{total} risks found",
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
    """Get cost model summary for a project from its first BOQ."""
    try:
        from app.modules.boq.service import BOQService

        try:
            pid = _parse_uuid(args.get("project_id"), "project_id")
            await _require_project_access(session, pid, user_id)
        except ToolAuthError as _te:
            return _auth_error(str(_te))
        svc = BOQService(session)
        boqs, _ = await svc.list_boqs_for_project(pid, limit=1)
        if not boqs:
            return {
                "renderer": "cost_model",
                "data": {},
                "summary": "No BOQs found - cannot compute cost model",
            }

        boq = boqs[0]
        structured = await svc.get_boq_structured(boq.id)

        # Extract cost breakdown
        sections = []
        for sec in getattr(structured, "sections", []):
            sections.append(
                {
                    "title": getattr(sec, "title", ""),
                    "subtotal": float(getattr(sec, "subtotal", 0)),
                    "position_count": len(getattr(sec, "positions", [])),
                }
            )

        markups = []
        for m in getattr(structured, "markups", []):
            markups.append(
                {
                    "name": getattr(m, "name", ""),
                    "category": getattr(m, "category", ""),
                    "percentage": float(getattr(m, "percentage", 0)),
                    "amount": float(getattr(m, "amount", 0)),
                }
            )

        return {
            "renderer": "cost_model",
            "data": {
                "boq_id": str(boq.id),
                "boq_name": boq.name,
                "direct_cost": float(getattr(structured, "direct_cost", 0)),
                "net_total": float(getattr(structured, "net_total", 0)),
                "grand_total": float(getattr(structured, "grand_total", 0)),
                "sections": sections,
                "markups": markups,
            },
            "summary": (
                f"Cost model for '{boq.name}': "
                f"direct={getattr(structured, 'direct_cost', 0)}, "
                f"grand total={getattr(structured, 'grand_total', 0)}"
            ),
        }
    except Exception as exc:
        logger.exception("handle_get_cost_model failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}


async def handle_compare_projects(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Compare key metrics across multiple projects."""
    try:
        from app.config import get_settings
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
        comparisons = []
        for pid in project_ids:
            try:
                p = await svc.get_project(pid)
                comparisons.append(
                    {
                        "id": str(p.id),
                        "name": p.name,
                        "code": getattr(p, "project_code", ""),
                        "status": p.status,
                        "contract_value": float(getattr(p, "contract_value", 0) or 0),
                        "budget_estimate": float(getattr(p, "budget_estimate", 0) or 0),
                        "region": getattr(p, "region", ""),
                        "currency": getattr(p, "currency", "") or "",
                    }
                )
            except Exception:
                comparisons.append({"id": str(pid), "error": "Project not found"})

        return {
            "renderer": "project_comparison",
            "data": {"projects": comparisons},
            "summary": f"Compared {len(comparisons)} projects",
        }
    except Exception as exc:
        logger.exception("handle_compare_projects failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}


async def handle_run_validation(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Trigger validation for a project and return results."""
    try:
        from app.modules.validation.repository import ValidationReportRepository

        try:
            pid = _parse_uuid(args.get("project_id"), "project_id")
            await _require_project_access(session, pid, user_id)
        except ToolAuthError as _te:
            return _auth_error(str(_te))
        repo = ValidationReportRepository(session)
        # Return the most recent validation reports
        reports = await repo.list_for_project(pid, limit=5)

        if not reports:
            return {
                "renderer": "validation_dashboard",
                "data": {"reports": []},
                "summary": "No validation reports available. Run validation from the Validation module first.",
            }

        total = await repo.count_for_project(pid)
        report_list = []
        for r in reports:
            report_list.append(
                {
                    "id": str(r.id),
                    "target_type": r.target_type,
                    "rule_set": r.rule_set,
                    "status": r.status,
                    "score": str(r.score) if r.score else None,
                    "total_rules": getattr(r, "total_rules", 0),
                    "passed_count": getattr(r, "passed_count", 0),
                    "warning_count": getattr(r, "warning_count", 0),
                    "error_count": getattr(r, "error_count", 0),
                    "created_at": str(r.created_at),
                }
            )

        return {
            "renderer": "validation_dashboard",
            "data": {"reports": report_list, "total": total},
            "summary": f"Latest validation: {reports[0].status} (score: {reports[0].score})",
        }
    except Exception as exc:
        logger.exception("handle_run_validation failed")
        return {"renderer": "error", "data": {"error": str(exc)}, "summary": f"Error: {exc}"}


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
# / ``run_validation`` (the latter returns a report from the persisted
# ValidationReport table - no mutation, no side effects).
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
