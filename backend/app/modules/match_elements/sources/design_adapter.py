# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Design source adapter - reads a design revision package (``ddc-groups/1``).

One source element per match group: a construction type (``type_key``) or,
when the type has a build-up, one per layer of it. ``groups.json`` is read
when the package carries it; otherwise the ``elements.parquet`` rows are
grouped by ``type_key``. The element keys of a group travel in
``attributes["_group_meta"]["element_keys"]`` so a BOQ line links back to the
model; the source element's own id is the group key, which keeps the
service's id join (``MatchGroup.element_ids`` -> source element) intact.

Layer rows come from the ``layers`` column (contract ``layers/1``) or the
editor's ``props.DDC_Layers`` (``ddc-element-layers/4``: ``area_net_m2``,
``function_source``). A layer whose function was guessed, not chosen, is
marked ``needs_review`` so auto-estimate never confirms it on its own.
"""

from __future__ import annotations

import io
import json
import uuid
from collections import defaultdict
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.match_elements.sources.base import SourceElement

GROUPS_SCHEMA = "ddc-groups/1"
_QTY = ("length_m", "area_m2", "area_gross_m2", "volume_m3", "volume_gross_m3", "weight_kg")
_REASON = "DDC_QtyReason."
_LAYER_WHY = "DDC_QtyLayer."


class DesignPackageMissing(Exception):
    """The session names no readable design revision package."""


def _json(raw: Any) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return json.loads(raw)
        except ValueError:
            return None
    return None


def _props(row: dict[str, Any]) -> dict[str, Any]:
    p = _json(row.get("props"))
    return p if isinstance(p, dict) else {}


def _f(v: Any) -> float | None:
    try:
        out = float(v)
    except (TypeError, ValueError):
        return None
    return out if out == out else None  # NaN


def raw_layers(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Layer rows of one element: the ``layers`` column, else ``props.DDC_Layers``."""
    for src in (row.get("layers"), _props(row).get("DDC_Layers")):
        parsed = _json(src)
        if isinstance(parsed, list) and parsed:
            return [x for x in parsed if isinstance(x, dict)]
    return []


def normalise_layer(layer: dict[str, Any], index: int) -> dict[str, Any]:
    function = str(layer.get("function") or "").strip()
    guessed = layer.get("function_source") == "guessed" or bool(layer.get("function_guess")) or not function
    return {
        "function": function or "other",
        "material": layer.get("material"),
        "thickness_m": _f(layer.get("thickness_m")),
        "area_m2": _f(layer.get("area_m2") if layer.get("area_m2") is not None else layer.get("area_net_m2")),
        "volume_m3": _f(layer.get("volume_m3")),
        "index": int(layer.get("i", index)) if _f(layer.get("i", index)) is not None else index,
        "guessed": guessed,
    }


def layer_slots(layers: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """``(slot, layer)`` in build-up order; a repeated function gets ``#2``, ``#3``."""
    seen: dict[str, int] = defaultdict(int)
    out: list[tuple[str, dict[str, Any]]] = []
    for i, raw in enumerate(layers):
        layer = normalise_layer(raw, i)
        seen[layer["function"]] += 1
        n = seen[layer["function"]]
        out.append((layer["function"] if n == 1 else f"{layer['function']}#{n}", layer))
    return out


def group_key(type_key: str, slot: str | None) -> str:
    return f"type_key:{type_key}" + (f"|layer:{slot}" if slot else "")


def _weight_note(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    for r in rows:
        p = _props(r)
        reason = p.get(f"{_REASON}weight_kg")
        if reason:
            return {"reason": str(reason), "layer": p.get(f"{_LAYER_WHY}weight_kg")}
    return None


def _groups_from_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``ddc-groups/1`` entries derived from parquet rows grouped by ``type_key``."""
    by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        tk = r.get("type_key")
        if tk:
            by_type[str(tk)].append(r)
    out: list[dict[str, Any]] = []
    for tk, members in by_type.items():
        qty: dict[str, float] = defaultdict(float)
        for r in members:
            for k in _QTY:
                v = _f(r.get(k))
                if v is not None:
                    qty[k] += v
        # A weight is summed only when every element has one; never a partial sum.
        if any(_f(r.get("weight_kg")) is None for r in members):
            qty.pop("weight_kg", None)
        slots: dict[str, dict[str, Any]] = {}
        for r in members:
            for slot, layer in layer_slots(raw_layers(r)):
                acc = slots.setdefault(slot, {**layer, "area_m2": 0.0, "volume_m3": 0.0})
                acc["area_m2"] += layer["area_m2"] or 0.0
                acc["volume_m3"] += layer["volume_m3"] or 0.0
                acc["guessed"] = acc["guessed"] or layer["guessed"]
        first = members[0]
        out.append(
            {
                "type_key": tk,
                "label": first.get("name") or tk,
                "ifc_class": first.get("ifc_class"),
                "material": first.get("material"),
                "count": len(members),
                "quantities": dict(qty),
                "layers": list(slots.values()),
                "classification": _json(first.get("classification")) or {},
                "element_keys": [str(r.get("element_key") or r.get("id")) for r in members],
                "_weight_note": _weight_note(members),
            }
        )
    return out


def build_source_elements(
    groups_doc: dict[str, Any] | None,
    rows: list[dict[str, Any]],
    revision: dict[str, Any],
) -> list[SourceElement]:
    """Match-group source elements for one revision package.

    ``groups_doc`` wins when it is ``ddc-groups/1``; its groups without
    ``element_keys`` (allowed above 5 000 elements) join the rows by type_key.
    """
    if isinstance(groups_doc, dict) and groups_doc.get("schema") == GROUPS_SCHEMA:
        keys_by_type: dict[str, list[str]] = defaultdict(list)
        rows_by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            if r.get("type_key"):
                keys_by_type[str(r["type_key"])].append(str(r.get("element_key") or r.get("id")))
                rows_by_type[str(r["type_key"])].append(r)
        groups = []
        for g in groups_doc.get("groups") or []:
            if not isinstance(g, dict) or not g.get("type_key"):
                continue
            tk = str(g["type_key"])
            slots = [layer for _slot, layer in layer_slots(list(g.get("layers") or []))]
            groups.append(
                {
                    **g,
                    "layers": slots,
                    "element_keys": list(g.get("element_keys") or keys_by_type.get(tk, [])),
                    "_weight_note": _weight_note(rows_by_type.get(tk, [])),
                }
            )
    else:
        groups = _groups_from_rows(rows)

    out: list[SourceElement] = []
    for g in groups:
        tk = str(g["type_key"])
        label = str(g.get("label") or tk)
        ifc_class = g.get("ifc_class")
        classification = g.get("classification") if isinstance(g.get("classification"), dict) else {}
        count = int(g.get("count") or len(g.get("element_keys") or []) or 1)
        base_meta = {
            "type_key": tk,
            "label": label,
            "element_keys": list(g.get("element_keys") or []),
            "classification": classification,
            "design_revision_id": revision.get("id"),
            "design_revision_number": revision.get("number"),
            "bim_model_id": revision.get("bim_model_id"),
        }
        if g.get("_weight_note"):
            base_meta["quantity_notes"] = {"weight_kg": g["_weight_note"]}
        common = {
            "type_key": tk,
            "label": label,
            "cwicr_hint": classification.get("cwicr_hint"),
            "din276": classification.get("din276"),
            "_count": count,
        }
        pairs = _reslot(list(g.get("layers") or []))
        if not pairs:
            qty = {k: float(v) for k, v in (g.get("quantities") or {}).items() if _f(v) is not None}
            qty["count"] = float(count)
            key = group_key(tk, None)
            attrs = {
                **common,
                "ifc_class": ifc_class,
                "material": g.get("material"),
                "type_name": classification.get("cwicr_hint") or label,
                "layer_function": None,
                "_group_key": key,
                "_group_meta": {**base_meta, "layer_function": None},
            }
            out.append(_element(key, ifc_class, label, attrs, qty, revision))
            continue
        for slot, layer in pairs:
            key = group_key(tk, slot)
            qty = {k: layer[k] for k in ("area_m2", "volume_m3") if layer.get(k)}
            qty["count"] = float(count)
            hint = classification.get("cwicr_hint") if layer["function"] == "structure" else None
            text = hint or " ".join(x for x in (layer["function"].replace("_", " "), layer.get("material")) if x)
            # Only the structural layer keeps the element class; an IfcWall filter
            # would hide insulation, render and membrane work items.
            cls = ifc_class if layer["function"] == "structure" else None
            meta = {
                **base_meta,
                "layer_function": layer["function"],
                "layer_slot": slot,
                "layer_material": layer.get("material"),
                "function_guessed": bool(layer["guessed"]),
            }
            if layer["guessed"]:
                meta["needs_review"] = "layer_function_guessed"
            attrs = {
                **common,
                "ifc_class": cls,
                "material": layer.get("material"),
                "type_name": text,
                "thickness": layer.get("thickness_m"),
                "layer_function": layer["function"],
                "_group_key": key,
                "_group_meta": meta,
            }
            out.append(_element(key, cls, label, attrs, qty, revision))
    return out


def _reslot(layers: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """Slots for layers already normalised (rows path)."""
    seen: dict[str, int] = defaultdict(int)
    out = []
    for layer in layers:
        seen[layer["function"]] += 1
        n = seen[layer["function"]]
        out.append((layer["function"] if n == 1 else f"{layer['function']}#{n}", layer))
    return out


def _element(key: str, ifc_class: Any, label: str, attrs: dict, qty: dict, revision: dict) -> SourceElement:
    return SourceElement(
        id=key,
        category=str(ifc_class or "Unknown"),
        name=label,
        attributes=attrs,
        quantities=qty,
        raw_ref=str(revision.get("id") or ""),
    )


def read_parquet_rows(data: bytes) -> list[dict[str, Any]]:
    import pyarrow.parquet as pq

    return pq.read_table(io.BytesIO(data)).to_pylist()


class DesignSourceAdapter:
    """Reads the revision named by ``session.metadata_["design_revision_id"]``."""

    source_name: str = "design"

    def __init__(self, session: AsyncSession, match_session: Any = None) -> None:
        self.session = session
        self.match_session = match_session

    async def _revision(self):
        from app.modules.design.models import DesignRevision

        meta = getattr(self.match_session, "metadata_", None) or {}
        rid = meta.get("design_revision_id")
        if not rid:
            raise DesignPackageMissing("session has no design_revision_id")
        rev = await self.session.get(DesignRevision, uuid.UUID(str(rid)))
        if rev is None:
            raise DesignPackageMissing(f"design revision {rid} not found")
        return rev

    async def load_package(self) -> tuple[dict[str, Any] | None, list[dict[str, Any]], dict[str, Any]]:
        from app.core.storage import get_storage_backend
        from app.modules.design.revisions import file_key

        rev = await self._revision()
        backend = get_storage_backend()
        groups_doc = None
        try:
            groups_doc = _json((await backend.get(file_key(rev.storage_prefix, "groups.json"))).decode("utf-8"))
        except FileNotFoundError:
            groups_doc = None
        try:
            rows = read_parquet_rows(await backend.get(file_key(rev.storage_prefix, "elements.parquet")))
        except FileNotFoundError:
            rows = []
        except Exception as exc:  # noqa: BLE001 - any unreadable parquet is a package error, not a 500
            raise DesignPackageMissing(f"elements.parquet is unreadable: {type(exc).__name__}") from exc
        if not rows and groups_doc is None:
            raise DesignPackageMissing(f"design revision {rev.id} has no readable package")
        info = {
            "id": str(rev.id),
            "number": rev.number,
            "bim_model_id": str(rev.bim_model_id) if rev.bim_model_id else None,
        }
        return groups_doc, rows, info

    async def list_attribute_keys(self, project_id: uuid.UUID, **_: Any) -> list[str]:
        return ["type_key", "layer_function"]

    async def list_categories(self, project_id: uuid.UUID, **_: Any) -> list[tuple[str, int]]:
        counts: dict[str, int] = defaultdict(int)
        for e in await self.iter_elements(project_id=project_id):
            counts[e.category] += 1
        return sorted(counts.items(), key=lambda kv: -kv[1])

    async def iter_elements(
        self,
        *,
        project_id: uuid.UUID,
        filters: dict[str, list[Any]] | None = None,
        excluded_categories: list[str] | None = None,
        use_net_quantities: bool = True,
        **_: Any,
    ) -> list[SourceElement]:
        groups_doc, rows, info = await self.load_package()
        try:
            out = build_source_elements(groups_doc, rows, info)
        except (KeyError, TypeError, ValueError) as exc:
            raise DesignPackageMissing(f"package groups are malformed: {exc}") from exc
        if not out:
            raise DesignPackageMissing("package has no element types (type_key)")
        if filters:
            out = [
                e for e in out if all(e.attributes.get(k) in vals for k, vals in filters.items() if vals is not None)
            ]
        return out
