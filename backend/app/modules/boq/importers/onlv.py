# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""ÖNORM A 2063 (ONLV) bill of quantities reader, minimal.

Austria's LV interchange is an XML file in the namespace
``http://www.oenorm.at/schema/A2063/<edition>``. The standard and its schema
are sold by Austrian Standards, so this reader implements only the element
names that a publicly available ONLV file shows (an Austrian industry tender
text file) and nothing else::

    onlv / metadaten, entwurfs-lv / kenndaten (lvcode, lvbezeichnung, vorhaben, wkz)
    gliederung-lg / lg-liste / lg[@nr] / lg-eigenschaften / ueberschrift
        ulg-liste / ulg[@nr] / ulg-eigenschaften / ueberschrift
        positionen / grundtextnr[@nr] / grundtext / langtext
            folgeposition[@ftnr] / pos-eigenschaften:
                stichwort, langtext, einheit, lvmenge, pzzv, nichtangeboten, leistungsteil

What the reader does not know it keeps or reports, never drops silently:
unit prices, the quantity take-off (ONRE) and the exact numbering rule of the
position number are not verifiable from public material and are not read.
Every unread child of a position is copied into its metadata and listed in the
import fidelity report. The position number is composed as
``LG.ULG.Grundtext.Folgeposition`` with its four parts kept in the metadata.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar
from xml.etree import ElementTree as ET

from app.modules.boq.importers._base import ImportedBOQ, ImportedPosition, ImporterParseError
from app.modules.boq.importers._encoding import safe_float

_NS_MARK = b"oenorm.at/schema/A2063"
_KNOWN_POSITION_CHILDREN = frozenset(
    {"stichwort", "langtext", "herkunftskennzeichen", "einheit", "pzzv", "leistungsteil", "lvmenge", "nichtangeboten"}
)
_MAX_QTY = Decimal("99999999.999")
_MAX_KEPT_NODES = 500


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(parent: ET.Element | None, name: str) -> ET.Element | None:
    if parent is None:
        return None
    return next((c for c in parent if _local(c.tag) == name), None)


def _children(parent: ET.Element | None, name: str) -> list[ET.Element]:
    return [] if parent is None else [c for c in parent if _local(c.tag) == name]


def _text(parent: ET.Element | None, name: str) -> str:
    node = _child(parent, name)
    return " ".join("".join(node.itertext()).split()) if node is not None else ""


def _rich_lines(node: ET.Element | None) -> list[str]:
    """Plain lines of a ``langtext`` / ``vorbemerkung`` block (p, ul/li, br)."""
    if node is None:
        return []
    lines: list[str] = []
    for el in node:
        tag = _local(el.tag)
        if tag == "ul":
            lines.extend(f"- {' '.join(''.join(li.itertext()).split())}" for li in el if _local(li.tag) == "li")
        else:
            lines.extend(ln for ln in ("".join(el.itertext()).split("\n")) if ln.strip())
    return [" ".join(ln.split()) for ln in lines if ln.strip()]


def _tree(el: ET.Element, budget: list[int]) -> dict[str, Any]:
    budget[0] -= 1
    node: dict[str, Any] = {"tag": _local(el.tag)}
    if el.attrib:
        node["attrs"] = {_local(k): v for k, v in el.attrib.items()}
    if (el.text or "").strip():
        node["text"] = el.text.strip()
    kids = []
    for child in el:
        if budget[0] <= 0:
            node["truncated"] = True
            break
        kids.append(_tree(child, budget))
    if kids:
        node["children"] = kids
    return node


def _decimal(text: str) -> Decimal | None:
    raw = text.strip()
    if not raw:
        return None
    try:
        value = Decimal(str(safe_float(raw)))
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() else None


def _parse_sync(content: bytes) -> ImportedBOQ:
    # gaeb_common imports this package, so a module-level import is circular.
    from app.modules.boq.gaeb_common import parse_xml

    root = parse_xml(content, label="ÖNORM A 2063")
    if _local(root.tag) != "onlv":
        raise ImporterParseError("Not an ÖNORM A 2063 file: root element is not <onlv>", code="onlv_not_a_bill")
    result = ImportedBOQ(source_format="onlv", document_order=True)
    lv = _child(root, "entwurfs-lv")
    if lv is None:
        lv = next((c for c in root if _child(c, "gliederung-lg") is not None), None)
    if lv is None:
        raise ImporterParseError("The ÖNORM A 2063 file holds no bill (no LG structure found)", code="onlv_no_bill")

    header = _child(lv, "kenndaten")
    meta: dict[str, Any] = {"onlv_namespace": root.tag.split("}")[0].lstrip("{")}
    for key, tag in (("lv_code", "lvcode"), ("project", "vorhaben"), ("lv_name", "lvbezeichnung")):
        if _text(header, tag):
            meta[f"onlv_{key}"] = _text(header, tag)
    result.currency = _text(header, "wkz")[:3].upper()
    result.metadata = meta

    known_top = {"metadaten", "leistungsteiltabelle", "zugelassenenachlaesse", "entwurfs-lv"}
    for child in root:
        if _local(child.tag) not in known_top and child is not lv:
            _fidelity(result, "unsupported_element", _local(child.tag), "", f"Element {_local(child.tag)} is not read.")
    for child in lv:
        if _local(child.tag) not in {"kenndaten", "gliederung-lg"}:
            _fidelity(result, "unsupported_element", _local(child.tag), "", f"Element {_local(child.tag)} is not read.")

    items = sections = 0
    unread: dict[str, list[Any]] = {}

    def add_section(ordinal: str, title: str, kind: str, number: str, notes: list[str]) -> None:
        nonlocal sections
        sections += 1
        meta_s: dict[str, Any] = {"section_header": True, f"onlv_{kind}": number}
        if notes:
            meta_s["description_full"] = "\n".join(notes)
        result.positions.append(
            ImportedPosition(
                description=title or ordinal,
                ordinal=ordinal,
                unit="section",
                source="onlv_import",
                metadata=meta_s,
                is_section=True,
            )
        )

    def add_items(positions: ET.Element, lg_no: str, ulg_no: str, section: str) -> None:
        nonlocal items
        for gt in _children(positions, "grundtextnr"):
            gt_no = gt.get("nr", "")
            base = _rich_lines(_child(_child(gt, "grundtext"), "langtext"))
            for fp in _children(gt, "folgeposition"):
                ft_no = fp.get("ftnr", "")
                props = _child(fp, "pos-eigenschaften")
                if props is None:
                    continue
                ordinal = ".".join(p for p in (lg_no, ulg_no, gt_no, ft_no) if p)
                keyword = _text(props, "stichwort")
                follow = _rich_lines(_child(props, "langtext"))
                long_text = "\n".join([*base, *follow])
                unit = _text(props, "einheit")
                qty = _decimal(_text(props, "lvmenge"))
                if qty is not None and abs(qty) > _MAX_QTY:
                    _fidelity(result, "value_out_of_range", "lvmenge", ordinal, f"Quantity {qty} is out of range.")
                    qty = None
                metadata: dict[str, Any] = {
                    "import_section": section,
                    "onlv_lg": lg_no,
                    "onlv_ulg": ulg_no,
                    "onlv_grundtextnr": gt_no,
                    "onlv_folgeposition": ft_no,
                }
                if long_text:
                    metadata["description_full"] = long_text
                kind = _child(props, "pzzv")
                if kind is not None and len(kind):
                    metadata["onlv_position_kind"] = _local(kind[0].tag)
                if _child(props, "nichtangeboten") is not None:
                    metadata["onlv_not_offered"] = True
                if _text(props, "leistungsteil"):
                    metadata["onlv_leistungsteil"] = _text(props, "leistungsteil")
                kept = [_tree(c, [_MAX_KEPT_NODES]) for c in props if _local(c.tag) not in _KNOWN_POSITION_CHILDREN]
                if kept:
                    metadata["onlv_unmapped_elements"] = kept
                    for node in kept:
                        entry = unread.setdefault(node["tag"], [0, ordinal])
                        entry[0] += 1
                if qty is None:
                    metadata["onlv_quantity_missing"] = True
                result.positions.append(
                    ImportedPosition(
                        description=keyword or (long_text.split("\n")[0] if long_text else ordinal),
                        ordinal=ordinal,
                        unit=unit or "pcs",
                        quantity=float(qty) if qty is not None else 0.0,
                        source="onlv_import",
                        metadata=metadata,
                    )
                )
                items += 1

    for lg in _children(_child(_child(lv, "gliederung-lg"), "lg-liste"), "lg"):
        lg_no = lg.get("nr", "")
        props = _child(lg, "lg-eigenschaften")
        add_section(lg_no, _text(props, "ueberschrift"), "lg", lg_no, _rich_lines(_child(props, "vorbemerkung")))
        add_items_direct = _child(lg, "positionen")
        if add_items_direct is not None:
            add_items(add_items_direct, lg_no, "", lg_no)
        for ulg in _children(_child(lg, "ulg-liste"), "ulg"):
            ulg_no = ulg.get("nr", "")
            uprops = _child(ulg, "ulg-eigenschaften")
            ordinal = f"{lg_no}.{ulg_no}"
            add_section(
                ordinal, _text(uprops, "ueberschrift"), "ulg", ulg_no, _rich_lines(_child(uprops, "vorbemerkung"))
            )
            positions = _child(ulg, "positionen")
            if positions is not None:
                add_items(positions, lg_no, ulg_no, ordinal)

    for tag, (count, first) in sorted(unread.items()):
        _fidelity(
            result,
            "unsupported_element",
            tag,
            first,
            f"Position element {tag} is kept as data but not interpreted.",
            count=count,
        )
    if any(p.metadata.get("onlv_quantity_missing") for p in result.positions if not p.is_section):
        _fidelity(
            result, "missing_value", "lvmenge", "", "Positions without a quantity were imported with 0.", sev="info"
        )
    result.metadata.update({"onlv_sections": sections, "onlv_items": items})
    return result


def _fidelity(
    result: ImportedBOQ, kind: str, field_name: str, ref: str, detail: str, *, count: int = 1, sev: str = "warning"
) -> None:
    result.fidelity.append(
        {
            "severity": sev,
            "kind": kind,
            "field": field_name,
            "position_ref": ref,
            "count": count,
            "detail": detail,
        }
    )


class OnlvImporter:
    """ÖNORM A 2063 ONLV reader (hierarchy, texts, units, quantities)."""

    format_id: ClassVar[str] = "oenorm_a2063"
    extensions: ClassVar[tuple[str, ...]] = (".onlv",)
    display_name: ClassVar[str] = "ÖNORM A 2063 (ONLV)"
    rule_packs: ClassVar[tuple[str, ...]] = ("onorm",)

    @classmethod
    def detect(cls, head_bytes: bytes, filename: str) -> bool:
        if not head_bytes:
            return False
        name = (filename or "").lower()
        if name.endswith(cls.extensions):
            return True
        return name.endswith(".xml") and _NS_MARK in head_bytes[:4096]

    @classmethod
    async def parse(cls, content: bytes, *, locale: str = "en") -> ImportedBOQ:
        return await asyncio.to_thread(_parse_sync, content)
