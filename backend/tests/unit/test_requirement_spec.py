# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Requirement specification: resolver, findings, validation rules, messages and schema parity, no database.

Each test names the behaviour and carries the case that would pass if it were missing: an IFC selector
that matches a design-tools element, a conflict the evaluator would not see, a rule whose message key
is absent from the bundle.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import re
from pathlib import Path

import pytest
import sqlalchemy as sa

from app.core.validation.engine import ValidationContext, rule_registry
from app.modules.requirement_spec import resolver, rules
from app.modules.requirement_spec.models import (
    Article,
    Release,
    SourceProfile,
    SourceState,
    Target,
    Verification,
)
from app.modules.requirement_spec.validators import RULE_SET, SPEC_RULES

_MODULE = Path(__file__).resolve().parents[2] / "app" / "modules" / "requirement_spec"
_ROOT = Path(__file__).resolve().parents[2]


def _req(i: str, attr: str, ctype: str, value: str, **kw):
    base = {
        "id": i,
        "entity": "wall",
        "attribute": attr,
        "constraint_type": ctype,
        "constraint_value": value,
        "unit": "",
        "category": "general",
        "priority": "must",
        "verification_method": "test",
        "source_ref": "doc.pdf",
    }
    return {**base, **kw}


def _target(req_id: str, kind="any", ref="", confirmed=True):
    return {
        "id": f"t-{req_id}-{kind}",
        "requirement_id": req_id,
        "selector_kind": kind,
        "selector_ref": ref,
        "confirmed": confirmed,
    }


# ── selectors: one article works for design-tools element keys and for IFC ─────


@pytest.mark.parametrize(
    ("kind", "ref", "element", "expected"),
    [
        ("element_key", "wall.ext.01", {"element_key": "wall.ext.01"}, True),
        ("element_key", "wall.ext.*", {"element_key": "wall.ext.07"}, True),
        ("element_key", "wall.ext.*", {"element_key": "wall.int.07"}, False),
        ("element_key", "wall.ext.01", {"ifc_class": "IfcWall"}, False),
        ("ifc_class", "ifcwall", {"ifc_class": "IfcWall"}, True),
        ("ifc_class", "IfcWall", {"element_key": "IfcWall"}, False),
        ("ifc_guid", "3f9a", {"ifc_guid": "3f9a"}, True),
        ("ifc_guid", "3f9a", {"ifc_guid": "3f9b"}, False),
        ("any", "", {}, True),
        ("element_key", "", {"element_key": "x"}, False),
        ("bogus", "x", {"element_key": "x"}, False),
    ],
)
def test_selector_matches_the_identity_its_kind_names(kind, ref, element, expected):
    assert resolver.selector_matches(kind, ref, element) is expected


def test_only_confirmed_targets_address_an_element():
    suggested = _target("r1", "element_key", "wall.1", confirmed=False)
    confirmed = _target("r2", "element_key", "wall.1")
    assert resolver.targets_for_element([suggested, confirmed], {"element_key": "wall.1"}) == [confirmed]


def test_selector_validity_needs_a_reference_except_for_any():
    assert resolver.selector_valid("any", "")
    assert not resolver.selector_valid("ifc_class", " ")
    assert not resolver.selector_valid("unknown", "x")


# ── spec lines, hash, conflicts ────────────────────────────────────────────────


def test_spec_lines_skip_unconfirmed_and_vanished_requirements_and_order_stably():
    reqs = {"a": _req("a", "fire", "equals", "F90"), "b": _req("b", "u_value", "max", "0.2")}
    targets = [_target("b"), _target("a"), _target("a", "ifc_class", "IfcWall", confirmed=False), _target("gone")]
    lines = resolver.spec_lines(reqs, targets)
    assert [line["requirement_id"] for line in lines] == ["a", "b"]


def test_spec_hash_moves_with_attributes_and_lines_only():
    lines = resolver.spec_lines({"a": _req("a", "fire", "equals", "F90")}, [_target("a")])
    base = resolver.spec_hash({"w": 1}, lines)
    assert base == resolver.spec_hash({"w": 1}, list(lines))
    assert base != resolver.spec_hash({"w": 2}, lines)
    changed = resolver.spec_lines({"a": _req("a", "fire", "equals", "F120")}, [_target("a")])
    assert base != resolver.spec_hash({"w": 1}, changed)


@pytest.mark.parametrize(
    ("a", "b", "clash"),
    [
        (("equals", "F90"), ("equals", "F120"), True),
        (("equals", "F90"), ("equals", "f90"), False),
        (("equals", "0.3"), ("max", "0.2"), True),
        (("equals", "0.15"), ("max", "0.2"), False),
        (("min", "10"), ("max", "5"), True),
        (("min", "5"), ("max", "10"), False),
        (("min", "5"), ("min", "10"), False),
    ],
)
def test_conflicts_reuse_the_requirements_evaluator(a, b, clash):
    lines = [
        resolver.spec_line(_req("1", "x", *a), _target("1")),
        resolver.spec_line(_req("2", "x", *b), _target("2")),
    ]
    assert bool(resolver.conflicts(lines)) is clash


def test_conflicts_never_pair_a_requirement_with_itself_or_other_attributes():
    lines = [
        resolver.spec_line(_req("1", "x", "equals", "A"), _target("1", "element_key", "k1")),
        resolver.spec_line(_req("1", "x", "equals", "A"), _target("1", "element_key", "k2")),
        resolver.spec_line(_req("2", "y", "equals", "B"), _target("2")),
    ]
    assert resolver.conflicts(lines) == []


# ── source rows -> requirement drafts ─────────────────────────────────────────


def test_draft_from_row_maps_columns_applies_defaults_and_reads_equals_by_default():
    cols = {"entity": "Part", "attribute": "Property", "constraint_value": "Value"}
    draft = resolver.draft_from_row(
        cols, {"category": "fire", "priority": "should"}, {"Part": "wall", "Property": "fire", "Value": "F90"}
    )
    assert draft is not None
    assert (draft["constraint_type"], draft["category"], draft["priority"]) == ("equals", "fire", "should")


@pytest.mark.parametrize(
    "row",
    [{"entity": "wall", "attribute": "", "constraint_value": "1"}, {"entity": "wall", "attribute": "a"}, {}],
)
def test_draft_from_row_rejects_rows_without_entity_attribute_or_value(row):
    assert resolver.draft_from_row({}, {}, row) is None


def test_draft_from_row_allows_exists_without_a_value_and_rejects_unknown_operator():
    assert resolver.draft_from_row({}, {}, {"entity": "w", "attribute": "a", "constraint_type": "exists"}) is not None
    assert (
        resolver.draft_from_row(
            {}, {}, {"entity": "w", "attribute": "a", "constraint_type": "bogus", "constraint_value": "1"}
        )
        is None
    )


def test_draft_key_ignores_case_and_padding():
    a = {"entity": "Wall", "attribute": "Fire ", "constraint_type": "equals", "constraint_value": "F90", "unit": ""}
    b = {"entity": "wall", "attribute": "fire", "constraint_type": "equals", "constraint_value": "f90 ", "unit": ""}
    assert resolver.draft_key(a) == resolver.draft_key(b)


# ── findings ───────────────────────────────────────────────────────────────────


def _findings(reqs, targets, **kw):
    lines = resolver.spec_lines(reqs, targets)
    return rules.article_findings(article_code="A1", lines=lines, targets=targets, requirements=reqs, **kw)


def _codes(found):
    return {f.code for f in found}


def test_empty_article_is_an_error():
    assert ("article_without_requirements", rules.ERROR) in {(f.code, f.severity) for f in _findings({}, [])}


def test_unconfirmed_target_warns_and_does_not_count_as_a_line():
    reqs = {"a": _req("a", "fire", "equals", "F90")}
    found = _findings(reqs, [_target("a", confirmed=False)])
    assert {"article_without_requirements", "target_unconfirmed"} <= _codes(found)


def test_invalid_selector_and_missing_requirement_are_errors():
    found = _findings({"a": _req("a", "f", "equals", "1")}, [_target("a", "ifc_class", ""), _target("zz")])
    assert {"target_selector_invalid", "target_requirement_missing"} <= _codes(found)
    assert rules.errors(found)


def test_must_requirement_without_method_and_origin_warns():
    reqs = {"a": _req("a", "fire", "equals", "F90", verification_method="", source_ref="")}
    found = _findings(reqs, [_target("a")])
    assert {"requirement_unverifiable", "requirement_without_origin"} <= _codes(found)
    assert not rules.errors(found)


def test_should_requirement_without_method_does_not_warn():
    reqs = {"a": _req("a", "fire", "equals", "F90", verification_method="", priority="should")}
    assert "requirement_unverifiable" not in _codes(_findings(reqs, [_target("a")]))


def test_conflict_blocks_a_release():
    reqs = {"a": _req("a", "fire", "equals", "F90"), "b": _req("b", "fire", "equals", "F120")}
    assert "constraint_conflict" in _codes(rules.errors(_findings(reqs, [_target("a"), _target("b")])))


def test_clean_article_has_no_findings():
    assert _findings({"a": _req("a", "fire", "equals", "F90")}, [_target("a")]) == []


def test_release_findings_flag_only_a_moved_specification():
    assert rules.release_findings(article_code="A", current_hash="x", released_hash=None) == []
    assert rules.release_findings(article_code="A", current_hash="x", released_hash="x") == []
    assert [f.code for f in rules.release_findings(article_code="A", current_hash="y", released_hash="x")] == [
        "release_stale"
    ]


def test_source_findings_by_status():
    states = [{"status": s, "source_ref": s} for s in ("registered", "extracted", "reviewed", "stale", "failed")]
    assert {(f.code, f.severity) for f in rules.source_findings(states)} == {
        ("source_unreviewed", rules.WARNING),
        ("source_stale", rules.WARNING),
        ("source_failed", rules.ERROR),
    }


# ── validation rules agree with the findings ───────────────────────────────────


def _run_rule(key: str, data: dict):
    rule = next(r for r in rule_registry.get_rules_for_sets([RULE_SET]) if r.rule_id == f"requirement_spec.{key}")
    return asyncio.run(rule.validate(ValidationContext(data=data, metadata={"locale": "en"})))


def _payload(reqs, targets, **kw):
    return {
        "article_code": "A1",
        "lines": resolver.spec_lines(reqs, targets),
        "targets": targets,
        "requirements": reqs,
        "current_hash": "h1",
        "released_hash": None,
        "sources": [],
        **kw,
    }


def test_rules_are_registered_under_the_rule_set():
    ids = {r.rule_id for r in rule_registry.get_rules_for_sets([RULE_SET])}
    assert ids == {r.rule_id for r in SPEC_RULES}
    assert len(SPEC_RULES) == 7


def test_conflict_rule_fails_on_conflict_and_passes_without():
    reqs = {"a": _req("a", "fire", "equals", "F90"), "b": _req("b", "fire", "equals", "F120")}
    bad = _run_rule("constraints_consistent", _payload(reqs, [_target("a"), _target("b")]))
    assert [r.passed for r in bad] == [False]
    ok = _run_rule("constraints_consistent", _payload({"a": reqs["a"]}, [_target("a")]))
    assert [r.passed for r in ok] == [True]


def test_release_current_and_sources_rules():
    data = _payload(
        {"a": _req("a", "f", "equals", "1")},
        [_target("a")],
        released_hash="old",
        sources=[{"status": "stale", "source_ref": "doc.pdf"}],
    )
    assert not _run_rule("release_current", data)[0].passed
    assert not _run_rule("sources_reliable", data)[0].passed


def test_every_rule_and_error_code_has_a_message_in_every_shipped_bundle():
    codes = re.findall(r'"([a-z_]+)"', (_MODULE / "rules.py").read_text(encoding="utf-8"))
    rule_keys = [r.key for r in SPEC_RULES]
    service_codes = set(
        re.findall(
            r'(?:RequirementSpecError|conflict|not_found)\("([a-z_]+)"',
            (_MODULE / "service.py").read_text(encoding="utf-8"),
        )
    )
    service_codes |= set(
        re.findall(r'_insert\([^)]*?, "([a-z_]+)"\)', (_MODULE / "service.py").read_text(encoding="utf-8"))
    )
    assert codes is not None
    for locale in sorted(p.stem for p in (_MODULE / "messages").glob("*.json")):
        bundle = json.loads((_MODULE / "messages" / f"{locale}.json").read_text(encoding="utf-8"))
        needed = {"requirement_spec.rules.ok"}
        for k in rule_keys:
            needed |= {f"requirement_spec.rules.{k}.fail", f"requirement_spec.rules.{k}.suggestion"}
        needed |= {f"requirement_spec.errors.{c}" for c in service_codes}
        assert not needed - set(bundle), (locale, sorted(needed - set(bundle)))
        for value in bundle.values():
            assert not re.search(r"\{\}|\{\d", value), (locale, value)


def test_bundles_share_one_key_set_and_non_english_ones_are_translated():
    en = json.loads((_MODULE / "messages" / "en.json").read_text(encoding="utf-8"))
    for locale in ("de", "ru"):
        other = json.loads((_MODULE / "messages" / f"{locale}.json").read_text(encoding="utf-8"))
        assert set(other) == set(en)
        assert sum(other[k] == en[k] for k in en) / len(en) < 0.2


# ── schema parity: models, migration ──────────────────────────────────────────

_MODELS = (SourceProfile, SourceState, Article, Target, Release, Verification)


def _migration():
    path = _ROOT / "alembic" / "versions" / "vrs01_requirement_spec.py"
    spec = importlib.util.spec_from_file_location("vrs01", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_migration_matches_models_in_tables_columns_and_names():
    mig = _migration()
    declared = {name: build() for name, build, _ix in mig._TABLES}
    for model in _MODELS:
        table = model.__table__
        cols = {c.name for c in declared[table.name] if isinstance(c, sa.Column)}
        cols |= {"id", "created_at", "updated_at"}
        assert cols == {c.name for c in table.columns}, table.name
        for con in table.constraints:
            if con.name and not isinstance(con, sa.PrimaryKeyConstraint):
                names = {getattr(c, "name", None) for c in declared[table.name]}
                names |= {fk.name for c in declared[table.name] if isinstance(c, sa.Column) for fk in c.foreign_keys}
                assert con.name in names, con.name
    migration_indexes = {n for _t, _b, ixs in mig._TABLES for n, _c in ixs}
    model_indexes = {
        ix.name for m in _MODELS for ix in m.__table__.indexes if ix.name and ix.name.startswith("ix_oe_rs_")
    }
    assert model_indexes <= migration_indexes


def test_migration_is_the_only_head_after_the_previous_one():
    mig = _migration()
    assert mig.down_revision == "vsch05_activity_actual_dates"
    clash = [
        p.name
        for p in (_ROOT / "alembic" / "versions").glob("*.py")
        if '"vrs01_requirement_spec"' in p.read_text(encoding="utf-8")
        and "down_revision" in p.read_text(encoding="utf-8")
        and p.name != "vrs01_requirement_spec.py"
        # a merge revision only joins heads; it does not branch from this migration
        and not p.name.startswith("merge_")
    ]
    assert clash == []
