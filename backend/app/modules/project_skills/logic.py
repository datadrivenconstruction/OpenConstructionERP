# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pure project-skill logic: templates, rule checks, relevance and the token-budgeted context.

No database and no session here, so every check is unit-testable and the same
function answers the API "test a skill", the agent tools and the document
controller.
"""

from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.project_skills import estimate_tokens

_TEMPLATES_PATH = Path(__file__).resolve().parents[2] / "core" / "country_data" / "project_skill_templates.json"

# Country code -> preset. Anything else seeds the neutral ISO 19650 preset.
_COUNTRY_PRESET = {"GB": "UK", "UK": "UK", "DE": "DE", "FR": "FR", "US": "US", "RU": "RU", "KZ": "KZ", "AE": "AE"}
DEFAULT_PRESET = "iso19650"


@lru_cache(maxsize=1)
def _templates() -> dict[str, Any]:
    with _TEMPLATES_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)["presets"]


def preset_names() -> list[dict[str, str]]:
    """Every preset as ``{"key", "name"}``."""
    return [{"key": k, "name": v.get("name", k)} for k, v in _templates().items()]


def preset_for_country(country_code: str | None) -> str:
    return _COUNTRY_PRESET.get((country_code or "").upper(), DEFAULT_PRESET)


def preset_skills(preset: str) -> list[dict[str, Any]]:
    """The skills of ``preset`` with its ``extends`` chain resolved (child replaces parent by key)."""
    presets = _templates()
    if preset not in presets:
        msg = f"Unknown preset: {preset}"
        raise KeyError(msg)
    chain: list[str] = []
    cur: str | None = preset
    while cur and cur not in chain:
        chain.append(cur)
        cur = presets.get(cur, {}).get("extends")
    merged: dict[str, dict[str, Any]] = {}
    for name in reversed(chain):
        for skill in presets[name].get("skills", []):
            merged[skill["key"]] = {**skill, "source": preset}
    return sorted(merged.values(), key=lambda s: -int(s.get("priority", 50)))


# ── Rule checks ─────────────────────────────────────────────────────────────


def _field_ok(field: dict[str, Any], value: str) -> bool:
    allowed = field.get("allowed")
    if isinstance(allowed, list) and allowed:
        return value in {str(a) for a in allowed}
    pattern = field.get("pattern")
    if isinstance(pattern, str) and pattern:
        from app.modules.validation.rules.bim_element_rule import _is_pattern_safe

        try:
            # A nested repeat in a stored rule can hold a worker for hours on one long name.
            return _is_pattern_safe(pattern) and re.fullmatch(pattern, value) is not None
        except re.error:
            return False
    return bool(value)


def _strip_extension(name: str) -> str:
    return re.sub(
        r"\.(pdf|dwg|dxf|ifc|rvt|docx?|xlsx?|pptx?|zip|png|jpe?g|tiff?|txt|csv|nwd|nwc)$", "", name, flags=re.I
    )


def suggest_name(rule: dict[str, Any], name: str) -> str:
    """A mechanical correction: extension dropped, upper case, spaces and underscores to the separator."""
    sep = str(rule.get("separator") or "-")
    base = _strip_extension(name.strip())
    base = re.sub(r"[\s_]+", sep, base).upper()
    base = re.sub(re.escape(sep) + "{2,}", sep, base)
    return base.strip(sep)


def check_name(rule: dict[str, Any], name: str) -> dict[str, Any]:
    """Check ``name`` against a naming rule; violations name the failing field."""
    fields = [f for f in rule.get("fields") or [] if isinstance(f, dict)]
    if not fields:
        return {"ok": True, "violations": [], "configured": False}
    sep = str(rule.get("separator") or "-")
    value = _strip_extension((name or "").strip())
    parts = value.split(sep) if value else []
    violations: list[dict[str, Any]] = []
    if len(parts) != len(fields):
        violations.append(
            {"field": "*", "value": value, "code": "field_count", "expected": len(fields), "found": len(parts)}
        )
    for i, field in enumerate(fields):
        part = parts[i] if i < len(parts) else ""
        if not _field_ok(field, part):
            item: dict[str, Any] = {"field": field.get("name", str(i)), "value": part, "code": "field_invalid"}
            if field.get("allowed"):
                item["allowed"] = list(field["allowed"])[:30]
            if field.get("pattern"):
                item["pattern"] = field["pattern"]
            violations.append(item)
    out: dict[str, Any] = {"ok": not violations, "violations": violations, "configured": True}
    if violations:
        suggestion = suggest_name(rule, name)
        if suggestion != value and not check_name(rule, suggestion)["violations"]:
            out["suggestion"] = suggestion
    return out


def _norm_sheet(code: str) -> str:
    return re.sub(r"[\s_.\-]+", "", str(code)).upper()


def check_sheets(rule: dict[str, Any], sheet_numbers: list[str]) -> dict[str, Any]:
    """Compare delivered sheet numbers with the required sheet set."""
    required = [r if isinstance(r, dict) else {"code": str(r)} for r in rule.get("required_sheets") or []]
    if not required:
        return {"configured": False, "complete": True, "missing": [], "expected": 0}
    have = {_norm_sheet(s) for s in sheet_numbers if s}
    missing = [str(r.get("code")) for r in required if _norm_sheet(str(r.get("code"))) not in have]
    req_norm = {_norm_sheet(str(r.get("code"))) for r in required}
    extra = sorted(s for s in sheet_numbers if s and _norm_sheet(s) not in req_norm)
    return {
        "configured": True,
        "complete": not missing,
        "missing": missing,
        "extra": extra,
        "expected": len(required),
        "delivered": len(required) - len(missing),
    }


def allowed_status_codes(rule: dict[str, Any], state: str) -> list[str]:
    by_state = rule.get("by_state") or {}
    return [str(c) for c in by_state.get((state or "").lower(), [])]


def check_status(rule: dict[str, Any], state: str, code: str | None) -> dict[str, Any]:
    """Is status ``code`` allowed in CDE ``state``? A blank code is not checked."""
    allowed = allowed_status_codes(rule, state)
    if not code or not allowed:
        return {"ok": True, "allowed": allowed, "configured": bool(allowed)}
    ok = code.upper() in {a.upper() for a in allowed}
    out: dict[str, Any] = {"ok": ok, "allowed": allowed, "configured": True}
    if not ok and len(allowed) == 1:
        out["suggestion"] = allowed[0]
    return out


# ── Relevance and context ───────────────────────────────────────────────────

_WORD = re.compile(r"\w+", re.UNICODE)


def _words(text: str) -> set[str]:
    folded = unicodedata.normalize("NFKD", text.lower())
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return {w for w in _WORD.findall(folded) if len(w) > 2}


def skill_text(skill: dict[str, Any]) -> str:
    """A skill rendered for people and models: title, instructions, rule, examples."""
    lines = [f"## {skill.get('title') or skill.get('key')} [{skill.get('key')} v{skill.get('version', 1)}]"]
    if skill.get("instructions"):
        lines.append(str(skill["instructions"]).strip())
    rule = skill.get("rule") or {}
    if rule:
        lines.append("Rule: " + json.dumps(rule, ensure_ascii=False, separators=(",", ":")))
    for ex in (skill.get("examples") or [])[:4]:
        if isinstance(ex, dict) and ex.get("value"):
            mark = "valid" if ex.get("valid", True) else "invalid"
            note = f" ({ex['note']})" if ex.get("note") else ""
            lines.append(f"Example, {mark}: {ex['value']}{note}")
    return "\n".join(lines)


def rank_skills(skills: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """Relevant first: word overlap with the query, then the skill's own priority."""
    q = _words(query or "")

    def score(s: dict[str, Any]) -> tuple[float, int]:
        hay = _words(" ".join(str(s.get(k) or "") for k in ("key", "kind", "title", "instructions")))
        hay |= _words(" ".join(str(t) for t in s.get("tags") or []))
        overlap = len(q & hay) / (len(q) or 1)
        return (overlap, int(s.get("priority", 50)))

    return sorted(skills, key=score, reverse=True)


CONTEXT_HEADER = (
    "# Project rules (project skills)\n"
    "These are the agreed rules of this project. Apply them, cite the rule key when you rely on one, and never "
    "invent a rule that is not listed. Use the tool list_project_rules for the full text."
)


def render_context(skills: list[dict[str, Any]], query: str, budget_tokens: int) -> str:
    """Skills as a system-prompt block within ``budget_tokens``; those left out are listed by key."""
    if not skills or budget_tokens <= 0:
        return ""
    ranked = rank_skills(skills, query)
    # Room for the index of every key is reserved first, so the block never overruns the budget.
    reserve = estimate_tokens(_INDEX_PREFIX + ", ".join(str(s.get("key")) for s in ranked)) + 2
    used = estimate_tokens(CONTEXT_HEADER) + reserve
    if used > budget_tokens:
        return ""
    blocks: list[str] = []
    left_out: list[str] = []
    for skill in ranked:
        text = skill_text(skill)
        cost = estimate_tokens(text) + 1
        if used + cost <= budget_tokens:
            blocks.append(text)
            used += cost
        else:
            left_out.append(str(skill.get("key")))
    out = [CONTEXT_HEADER, *blocks]
    if left_out:
        out.append(_INDEX_PREFIX + ", ".join(left_out))
    return "\n\n".join(out)


_INDEX_PREFIX = "Not shown here (call list_project_rules with the key): "


def find_norms(skills: list[dict[str, Any]], query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Norms listed in ``norms`` skills that match ``query`` (all of them for an empty query)."""
    q = _words(query or "")
    found: list[tuple[int, dict[str, Any]]] = []
    for skill in skills:
        for norm in (skill.get("rule") or {}).get("norms") or []:
            if not isinstance(norm, dict):
                continue
            hay = _words(f"{norm.get('code', '')} {norm.get('title', '')} {norm.get('clause', '')}")
            hit = len(q & hay)
            if hit or not q:
                found.append((hit, {**norm, "skill_key": skill.get("key"), "status": skill.get("status")}))
    found.sort(key=lambda x: -x[0])
    return [n for _, n in found[:limit]]


def try_skill(skill: dict[str, Any], sample: str, *, state: str | None = None) -> dict[str, Any]:
    """Run a skill's rule against a sample value, as the editor's "test" button does."""
    kind = skill.get("kind")
    rule = skill.get("rule") or {}
    if kind == "naming":
        return {"kind": kind, **check_name(rule, sample)}
    if kind == "sheet_set":
        sheets = [s.strip() for s in re.split(r"[,;\n]+", sample or "") if s.strip()]
        return {"kind": kind, **check_sheets(rule, sheets)}
    if kind == "status_codes":
        st, _, code = (sample or "").partition("/")
        if not code:
            st, code = state or "", st
        return {"kind": kind, "state": st, "code": code, **check_status(rule, st, code)}
    if kind == "norms":
        return {"kind": kind, "ok": True, "norms": find_norms([skill], sample)}
    return {"kind": kind, "ok": True, "configured": False}
