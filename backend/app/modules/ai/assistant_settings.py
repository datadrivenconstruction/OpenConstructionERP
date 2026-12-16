# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Company behaviour of the document chat and the AI takeoff.

Two separate blocks an admin sets without code:

* ``document_chat`` - model, temperature, standing instructions added to every chat prompt and
  which kinds of change the assistant may propose (always confirmed by a person).
* ``ai_takeoff`` - model, temperature, strictness (minimum confidence), standing instructions,
  default recognition profile, the label tolerance of the review and the calibration rule.

Provider and key stay in :mod:`app.modules.ai.tenant_settings` (bring your own key); this file
only says how the assistant behaves. Every change keeps the previous version so it can be undone.
The pure helpers take and return plain dicts so they test without a database.
"""

from __future__ import annotations

import copy
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai.models import AIAssistantSettings

SCOPE = "default"
MAX_INSTRUCTIONS = 4000
MAX_HISTORY = 20

# Levels of what the document chat may propose; each includes the ones before it.
ACTION_LEVELS = ("read_only", "measure", "measure_and_boq", "all")
MEASURE_ACTIONS = frozenset({"takeoff.propose_shapes", "takeoff.set_page_scale", "dwg.count_blocks"})
BOQ_ACTIONS = frozenset({"boq.add_position", "boq.update_position", "boq.add_markup", "bim.sum_to_boq"})
# The settings action itself is gated by role, not by the level it would change.
ALWAYS_ALLOWED = frozenset({"ai_settings.update"})
PAGE_SCOPES = ("all", "selected", "current")

DEFAULTS: dict[str, Any] = {
    "document_chat": {
        "model": "",
        "temperature": 0.2,
        "instructions": "",
        "allowed_actions": "all",
    },
    "ai_takeoff": {
        "model": "",
        "temperature": 0.0,
        "min_confidence": 0.7,
        "instructions": "",
        "default_profile_key": "",
        "label_tolerance_pct": 2.0,
        "require_calibration": True,
        "use_printed_scale": True,
        "page_scope": "current",
    },
}


def defaults() -> dict[str, Any]:
    return copy.deepcopy(DEFAULTS)


def normalize(raw: Any) -> dict[str, Any]:
    """Lay a stored or submitted document over the defaults; unknown keys are dropped."""
    out = defaults()
    if not isinstance(raw, dict):
        return out
    for block, fields in out.items():
        src = raw.get(block)
        if not isinstance(src, dict):
            continue
        for key in fields:
            if key in src and src[key] is not None:
                fields[key] = src[key]
    return out


def validate(cfg: dict[str, Any]) -> list[str]:
    """Error codes for a normalized document; empty when it can be saved."""
    errors: list[str] = []
    chat, take = cfg["document_chat"], cfg["ai_takeoff"]
    for name, block in (("document_chat", chat), ("ai_takeoff", take)):
        try:
            t = float(block["temperature"])
        except (TypeError, ValueError):
            t = -1.0
        if not 0.0 <= t <= 1.0:
            errors.append(f"{name}.temperature_out_of_range")
        if not isinstance(block["instructions"], str) or len(block["instructions"]) > MAX_INSTRUCTIONS:
            errors.append(f"{name}.instructions_too_long")
        if not isinstance(block["model"], str) or len(block["model"]) > 120:
            errors.append(f"{name}.model_invalid")
    if chat["allowed_actions"] not in ACTION_LEVELS:
        errors.append("document_chat.allowed_actions_invalid")
    try:
        mc = float(take["min_confidence"])
    except (TypeError, ValueError):
        mc = -1.0
    if not 0.0 <= mc <= 1.0:
        errors.append("ai_takeoff.min_confidence_out_of_range")
    try:
        tol = float(take["label_tolerance_pct"])
    except (TypeError, ValueError):
        tol = -1.0
    if not 0.0 <= tol <= 50.0:
        errors.append("ai_takeoff.label_tolerance_out_of_range")
    if take["page_scope"] not in PAGE_SCOPES:
        errors.append("ai_takeoff.page_scope_invalid")
    return errors


def action_allowed(cfg: dict[str, Any], action_type: str) -> bool:
    """Whether the company lets the chat propose ``action_type`` at all."""
    if action_type in ALWAYS_ALLOWED:
        return True
    level = cfg.get("document_chat", {}).get("allowed_actions", "all")
    if level == "all":
        return True
    if level == "read_only":
        return False
    if action_type in MEASURE_ACTIONS:
        return True
    return level == "measure_and_boq" and action_type in BOQ_ACTIONS


def instructions_block(cfg: dict[str, Any], surface: str) -> str:
    """The text appended to a prompt for ``surface`` (``document_chat`` or ``ai_takeoff``)."""
    text = str(cfg.get(surface, {}).get("instructions") or "").strip()
    if not text:
        return ""
    return f"\n\nCompany instructions (set by an administrator, follow them):\n{text}\n"


def diff(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    """Flat list of ``{path, before, after}`` for the fields that changed."""
    out: list[dict[str, Any]] = []
    for block, fields in after.items():
        for key, val in fields.items():
            old = before.get(block, {}).get(key)
            if old != val:
                out.append({"path": f"{block}.{key}", "before": old, "after": val})
    return out


def apply_patch(cfg: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """``patch`` is ``{"block.key": value}`` or nested ``{block: {key: value}}``."""
    merged = copy.deepcopy(cfg)
    for k, v in patch.items():
        if isinstance(v, dict) and k in merged:
            merged[k].update(v)
        elif "." in k:
            block, key = k.split(".", 1)
            merged.setdefault(block, {})[key] = v
    return normalize(merged)


# ── storage ─────────────────────────────────────────────────────────────────


async def get_row(session: AsyncSession) -> AIAssistantSettings | None:
    return (
        await session.execute(select(AIAssistantSettings).where(AIAssistantSettings.scope == SCOPE))
    ).scalar_one_or_none()


async def load(session: AsyncSession) -> dict[str, Any]:
    """The company document; defaults when nothing was saved (or the table is unreachable)."""
    try:
        row = await get_row(session)
    except Exception:  # noqa: BLE001 - a missing table must not break the chat
        return defaults()
    return normalize(row.config if row else None)


def view(row: AIAssistantSettings | None) -> dict[str, Any]:
    cfg = normalize(row.config if row else None)
    return {
        **cfg,
        "can_undo": bool(row and row.history),
        "updated_by": row.updated_by if row else "",
        "action_levels": list(ACTION_LEVELS),
        "page_scopes": list(PAGE_SCOPES),
    }


async def save(session: AsyncSession, cfg: dict[str, Any], *, user_id: str) -> AIAssistantSettings:
    """Store ``cfg`` (already validated) and push the previous version on the undo stack."""
    row = await get_row(session)
    if row is None:
        row = AIAssistantSettings(scope=SCOPE, config={}, history=[], updated_by="")
        session.add(row)
    prev = normalize(row.config) if row.config else None
    history = list(row.history or [])
    if prev is not None and prev != cfg:
        history = [*history, prev][-MAX_HISTORY:]
    row.config = copy.deepcopy(cfg)
    row.history = history
    row.updated_by = str(user_id)[:64]
    await session.flush()
    return row


async def undo(session: AsyncSession, *, user_id: str) -> AIAssistantSettings | None:
    """Restore the previous version; None when there is nothing to undo."""
    row = await get_row(session)
    if row is None or not row.history:
        return None
    history = list(row.history)
    row.config = history.pop()
    row.history = history
    row.updated_by = str(user_id)[:64]
    await session.flush()
    return row
