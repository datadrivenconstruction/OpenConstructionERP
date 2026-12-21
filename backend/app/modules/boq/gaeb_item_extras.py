# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""GAEB DA XML 3.3 item elements the bill itself has no column for.

The reader keeps the item children it does not map (price components,
alternative and lump-sum markers, quantity split, quantity determination) as
plain data in the position metadata. This module writes them back out, in the
element order and per phase exactly as the published 3.3 schemas allow, and says
what it could not write and why, so nothing is lost without a trace.

Only element names of the published schema appear here. A kept element that no
phase of the target allows, or whose value no longer matches the bill (a quantity
or unit price edited after the import), is reported instead of being written
with a stale number.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

# Item children per phase, in schema order. X84 (the bid) carries only prices.
_ALN = ("ALNGroupNo", "ALNSerNo", "Accepted")
_FLAGS = ("Provis", "ProvisAccpt", "LumpSumItem", "HourIt", "KeyIt", "UPBkdn", "MarkupIt")
_SIMPLE_BY_PHASE: dict[str, tuple[str, ...]] = {
    "81": (*_ALN, *_FLAGS),
    "82": (*_ALN, *_FLAGS),
    "83": (*_ALN[:2], *(f for f in _FLAGS if f != "ProvisAccpt")),
    # The published bid schema carries no position markers at all.
    "84": (),
    "85": (*_ALN[:2], *(f for f in _FLAGS if f != "ProvisAccpt")),
    "86": (*_ALN, *_FLAGS),
}
_QTY_PHASES = frozenset({"81", "82", "83", "85", "86"})
# The alternative-bid schema (X85) has no open-quantity flag.
_TBD_PHASES = frozenset({"81", "82", "83", "86"})
_PRICED_PHASES = frozenset({"81", "82", "84", "85", "86"})
_UP_COMPS = tuple(f"UPComp{i}" for i in range(1, 7))

# What the writer maps itself (or deliberately never carries) is not "unwritten".
_HANDLED_ELSEWHERE = frozenset({"Qty", "QU", "UP", "IT", "Description"})
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")
_YESNO = frozenset({"Yes", "No"})
# Largest total of kept nodes written back for one item (the reader's own cap).
_MAX_NODES = 5000


@dataclass
class ItemExtras:
    """What was written for one item and what was left out (tag, reason)."""

    written: list[str] = field(default_factory=list)
    dropped: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class UpCompInfo:
    """The BoQInfo declaration of the price components (count and labels)."""

    count: int
    labels: list[tuple[str, str]]


def _dec(value: Any) -> Decimal | None:
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def _kept(meta: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Kept item children by tag (first one wins; QtySplit is read separately)."""
    out: dict[str, dict[str, Any]] = {}
    for key in ("gaeb_price_components", "gaeb_unmapped_elements"):
        nodes = meta.get(key)
        if not isinstance(nodes, list):
            continue
        for node in nodes:
            if isinstance(node, dict) and isinstance(node.get("tag"), str):
                out.setdefault(node["tag"], node)
    return out


def _all_with_tag(meta: dict[str, Any], tag: str) -> list[dict[str, Any]]:
    nodes = meta.get("gaeb_unmapped_elements")
    if not isinstance(nodes, list):
        return []
    return [n for n in nodes if isinstance(n, dict) and n.get("tag") == tag]


def _leaf_text(node: dict[str, Any] | None) -> str:
    if not node or node.get("children"):
        return ""
    return str(node.get("text") or "").strip()


def _copy_tree(parent: ET.Element, node: dict[str, Any], budget: list[int]) -> bool:
    """Write a kept element tree; False when it is malformed or was truncated."""
    budget[0] -= 1
    tag = node.get("tag")
    if budget[0] < 0 or not isinstance(tag, str) or not _NAME.match(tag) or node.get("truncated"):
        return False
    el = ET.SubElement(parent, tag)
    attrs = node.get("attrs") or {}
    for name, value in attrs.items():
        if not isinstance(name, str) or not _NAME.match(name):
            return False
        el.set(name, str(value))
    if node.get("text"):
        el.text = str(node["text"])
    return all(_copy_tree(el, child, budget) for child in node.get("children") or [])


def _write_tree(parent: ET.Element, node: dict[str, Any]) -> bool:
    """Append ``node`` to ``parent`` unless it cannot be written whole."""
    scratch = ET.Element("scratch")
    if not _copy_tree(scratch, node, [_MAX_NODES]):
        return False
    parent.extend(list(scratch))
    return True


def _leaf(parent: ET.Element, tag: str, text: str) -> None:
    ET.SubElement(parent, tag).text = text


def _valid_simple(tag: str, text: str) -> bool:
    if tag in ("ALNGroupNo", "ALNSerNo"):
        limit = 999 if tag == "ALNGroupNo" else 9
        return text.isdigit() and int(text) <= limit
    if tag == "Accepted":
        return text in ("AltAccept", "BasReject")
    if tag == "Provis":
        return text in ("WithTotal", "WithoutTotal")
    return text in _YESNO


def write_flags(item: ET.Element, meta: dict[str, Any], phase: str, extras: ItemExtras, *, provis: str = "") -> None:
    """Alternative group and position-type markers, before the quantity.

    ``provis`` is the Bedarfsposition marker the writer already derives from
    ``gaeb_provis``; the kept copy of the same element is not written twice.
    """
    allowed = _SIMPLE_BY_PHASE.get(phase, ())
    kept = _kept(meta)
    pair = [t for t in ("ALNGroupNo", "ALNSerNo") if t in allowed]
    pair_ok = len(pair) == 2 and all(_valid_simple(t, _leaf_text(kept.get(t))) for t in pair)
    for tag in _ALN[:2]:
        node = kept.get(tag)
        if node is None:
            continue
        if pair_ok:
            _leaf(item, tag, _leaf_text(node))
            extras.written.append(tag)
        else:
            extras.dropped.append((tag, "not_in_phase" if tag not in allowed else "incomplete_group"))
    if "Accepted" in kept:
        text = _leaf_text(kept["Accepted"])
        if "Accepted" in allowed and pair_ok and _valid_simple("Accepted", text):
            _leaf(item, "Accepted", text)
            extras.written.append("Accepted")
        else:
            extras.dropped.append(("Accepted", "not_in_phase" if "Accepted" not in allowed else "incomplete_group"))
    if provis and "Provis" not in allowed:
        extras.dropped.append(("Provis", "not_in_phase"))
        provis = ""
    if provis:
        extras.written.append("Provis")
    for tag in _FLAGS:
        if tag == "Provis" and provis:
            # Written by the caller's own mapping, but it has to sit in schema order.
            _leaf(item, "Provis", provis)
            continue
        node = kept.get(tag)
        if node is None:
            continue
        text = _leaf_text(node)
        if tag not in allowed:
            extras.dropped.append((tag, "not_in_phase"))
        elif not _valid_simple(tag, text):
            extras.dropped.append((tag, "invalid_value"))
        else:
            _leaf(item, tag, text)
            extras.written.append(tag)


def qty_is_open(meta: dict[str, Any], phase: str) -> bool:
    """True when the file said the quantity is still to be determined."""
    return phase in _TBD_PHASES and _leaf_text(_kept(meta).get("QtyTBD")) == "Yes"


def write_quantity_marker(item: ET.Element, meta: dict[str, Any], phase: str, extras: ItemExtras) -> bool:
    """``QtyTBD`` (before ``Qty``). Returns True when written."""
    if "QtyTBD" not in _kept(meta):
        return False
    if not qty_is_open(meta, phase):
        extras.dropped.append(("QtyTBD", "not_in_phase" if phase not in _TBD_PHASES else "invalid_value"))
        return False
    _leaf(item, "QtyTBD", "Yes")
    extras.written.append("QtyTBD")
    return True


def write_qty_split(item: ET.Element, meta: dict[str, Any], phase: str, qty: str, extras: ItemExtras) -> None:
    """``QtySplit`` partial quantities, only while they still add up to ``Qty``."""
    splits = _all_with_tag(meta, "QtySplit")
    if not splits:
        return
    if phase not in _QTY_PHASES or qty_is_open(meta, phase):
        extras.dropped.append(("QtySplit", "not_in_phase"))
        return
    amounts: list[Decimal] = []
    for split in splits:
        kids = split.get("children") or []
        head = kids[0] if kids and isinstance(kids[0], dict) else {}
        if head.get("tag") == "Qty" and (d := _dec(head.get("text"))) is not None:
            amounts.append(d)
    total = _dec(qty)
    if len(amounts) != len(splits) or total is None or sum(amounts, Decimal(0)) != total:
        extras.dropped.append(("QtySplit", "quantity_changed"))
        return
    for split in splits:
        if not _write_tree(item, split):
            extras.dropped.append(("QtySplit", "truncated"))
            return
    extras.written.append("QtySplit")


def write_unit_price_components(item: ET.Element, meta: dict[str, Any], up: str, extras: ItemExtras) -> None:
    """``UPComp1..6`` right after ``UP``, only while ``UP`` still is the file's own."""
    kept = _kept(meta)
    nodes = [(tag, kept[tag]) for tag in _UP_COMPS if tag in kept]
    if not nodes:
        return
    if _dec(meta.get("gaeb_up")) != _dec(up) or _dec(up) is None:
        extras.dropped.extend((tag, "unit_price_changed") for tag, _ in nodes)
        return
    for tag, node in nodes:
        value = _dec(_leaf_text(node))
        if value is None:
            extras.dropped.append((tag, "invalid_value"))
            continue
        _leaf(item, tag, str(value.quantize(Decimal("0.001"))))
        extras.written.append(tag)


def write_discount(item: ET.Element, meta: dict[str, Any], up: str, it: str, extras: ItemExtras) -> None:
    """``DiscountPcnt`` after the components, only while ``UP`` and ``IT`` are the file's own."""
    node = _kept(meta).get("DiscountPcnt")
    if node is None:
        return
    value = _dec(_leaf_text(node))
    if value is None:
        extras.dropped.append(("DiscountPcnt", "invalid_value"))
    elif _dec(meta.get("gaeb_up")) != _dec(up) or _dec(meta.get("gaeb_it")) != _dec(it):
        extras.dropped.append(("DiscountPcnt", "price_changed"))
    else:
        _leaf(item, "DiscountPcnt", str(value.quantize(Decimal("0.000001"))))
        extras.written.append("DiscountPcnt")


def write_quantity_determination(item: ET.Element, meta: dict[str, Any], qty: str, extras: ItemExtras) -> None:
    """``QtyDeterm`` (the take-off rows), while its total still is the item's ``Qty``."""
    node = _kept(meta).get("QtyDeterm")
    if node is None:
        return
    head = next((c for c in node.get("children") or [] if isinstance(c, dict) and c.get("tag") == "Qty"), None)
    if head is None or _dec(head.get("text")) != _dec(qty) or _dec(qty) is None:
        extras.dropped.append(("QtyDeterm", "quantity_changed"))
        return
    if not _write_tree(item, node):
        extras.dropped.append(("QtyDeterm", "truncated"))
        return
    extras.written.append("QtyDeterm")


def unwritten_kept_tags(meta: dict[str, Any], extras: ItemExtras, phase: str) -> list[tuple[str, str]]:
    """Kept item children neither written nor already reported (no silent loss)."""
    done = set(extras.written) | {tag for tag, _ in extras.dropped}
    out: list[tuple[str, str]] = []
    for tag in _kept(meta):
        if tag in done or tag in _HANDLED_ELSEWHERE or tag == "UPBkdn" and "UPBkdn" in done:
            continue
        out.append((tag, "not_written"))
    return out


def up_comp_info(header: Any) -> UpCompInfo | None:
    """The price-component declaration kept from the source BoQInfo, if valid."""
    raw = header.get("up_comps") if isinstance(header, dict) else None
    if not isinstance(raw, dict):
        return None
    try:
        count = int(raw.get("count"))
    except (TypeError, ValueError):
        return None
    if count not in (0, 2, 3, 4, 5, 6):
        return None
    labels = [
        (str(entry.get("text") or "")[:20], str(entry.get("type") or "Unknown"))
        for entry in (raw.get("labels") or [])[:6]
        if isinstance(entry, dict)
    ]
    labels = [
        (t, k if k in {"Wages", "Materials", "Plant", "Miscellaneous", "Unknown"} else "Unknown") for t, k in labels
    ]
    return UpCompInfo(count=count, labels=labels)


def write_up_comp_info(boq_info: ET.Element, info: UpCompInfo | None, phase: str, insert_at: int) -> None:
    """``NoUPComps`` and ``LblUPComp1..6`` after ``BoQBkdn`` (phases that carry them)."""
    if info is None or phase == "84":
        return
    block = ET.Element("scratch")
    _leaf(block, "NoUPComps", str(info.count))
    for idx, (text, kind) in enumerate(info.labels, start=1):
        label = ET.SubElement(block, f"LblUPComp{idx}")
        label.text = text
        label.set("Type", kind)
    for offset, child in enumerate(list(block)):
        boq_info.insert(insert_at + offset, child)


#: Catalogue id of the BIM catalogue the exporter declares in ``BoQInfo``.
BIM_CTLG_ID = "oeBIM"
#: An IFC GlobalId: 22 characters of the IFC base-64 alphabet.
_IFC_GLOBAL_ID = re.compile(r"^[0-9A-Za-z_$]{22}$")


def ifc_global_ids(ids: Any) -> list[str]:
    """The IFC GlobalIds among a position's linked element ids, in order, once each.

    Other ids (database UUIDs, native CAD ids) mean nothing outside this
    installation, so they are not written into an exchange file.
    """
    out: list[str] = []
    for raw in ids or []:
        text = str(raw or "").strip()
        if _IFC_GLOBAL_ID.match(text) and text not in out:
            out.append(text)
    return out


def append_bim_catalogue(boq_info: ET.Element) -> None:
    """Declare the BIM catalogue the items' ``CtlgAssign`` refer to (after Totals, before QtyDetermInfo)."""
    ctlg = ET.Element("Ctlg")
    ET.SubElement(ctlg, "CtlgID").text = BIM_CTLG_ID
    ET.SubElement(ctlg, "CtlgType").text = "BIM"
    ET.SubElement(ctlg, "CtlgName").text = "IFC GlobalId"
    at = next((i for i, el in enumerate(boq_info) if el.tag == "QtyDetermInfo"), len(boq_info))
    boq_info.insert(at, ctlg)
