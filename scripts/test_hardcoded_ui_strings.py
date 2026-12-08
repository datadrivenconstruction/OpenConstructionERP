"""Tests for the hardcoded-string ratchet and the keys that replaced the literals."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_hardcoded_ui_strings as g  # noqa: E402
import i18n  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "frontend" / "src"
LOCALES = sorted(
    p.stem for p in (SRC / "app" / "locales").glob("*.ts") if p.stem not in ("en-US", "en-GB")
)


def _scan(src: str, rel: str = "features/x/A.tsx"):
    return g.scan_text(rel, src)


def test_selftest_passes():
    assert g.selftest() == 0


def test_jsx_text_is_found_and_translated_text_is_not():
    assert _scan("<p>Vector search not available</p>")
    assert not _scan("<p>{t('a.b', { defaultValue: 'Vector search not available' })}</p>")


def test_multiline_bare_text_between_tags_is_found():
    src = '<h3 className="x">\n  CWICR Vector Database\n</h3>\n'
    assert any(f[1] == "jsx_text" for f in _scan(src))


def test_generics_and_comparisons_are_not_jsx_text():
    assert not _scan("const m: Map<string, Promise<Foo>> = new Map();")
    assert not _scan("const v = a > 0 ? 'Yes' : 'No';")


def test_toast_literals_are_found_in_every_quoting_style():
    assert _scan("addToast({ type: 'error', title: 'Could not save the file' });") or _scan(
        "toast.error('Could not save the file')"
    )
    assert any(f[1] == "toast" for f in _scan("toast.error('Could not save the file')"))
    assert any(f[1] == "toast" for f in _scan("addToast({ title: `Failed to load ${n} vectors` })"))
    assert not _scan("addToast({ title: t('x.y', { defaultValue: 'Saved the file' }) })")


def test_option_table_labels_are_found_but_not_in_data_catalogues():
    src = "const O = [{ value: 'x', label: 'Latin America (Other)' }];"
    assert any(f[1] == "data_label" for f in _scan(src))
    assert not _scan(src, rel="features/cases/data/a.playbook.ts")


def test_comments_are_not_findings():
    assert not _scan("// <p>Hello there world</p>\n/* title: 'Hello there world' */")


def test_baseline_is_keyed_by_text_not_line():
    a = _scan("\n\n<p>Vector search not available</p>")
    b = _scan("<p>Vector search not available</p>")
    assert a == b


def test_diff_reports_new_and_stale():
    from collections import Counter

    cur = Counter({("f", "jsx_text", "A b"): 2})
    base = Counter({("f", "jsx_text", "A b"): 1, ("f", "jsx_text", "Gone x"): 1})
    new, stale = g.diff(cur, base)
    assert new == [(("f", "jsx_text", "A b"), 1)]
    assert stale == [(("f", "jsx_text", "Gone x"), 1)]


def _slug(s: str) -> str:
    return re.sub(r"^_+|_+$", "", re.sub(r"[^a-z0-9]+", "_", s.lower()))


def _option_keys() -> list[str]:
    """Every key the project pickers and the column presets ask for by computation."""
    create = (SRC / "features" / "projects" / "CreateProjectPage.tsx").read_text(encoding="utf-8")
    cur = (SRC / "features" / "projects" / "currencyGroups.ts").read_text(encoding="utf-8")
    keys: set[str] = set()
    for name, ns in (("REGION_GROUPS", "region"), ("STANDARD_GROUPS", "standard")):
        i = create.index("const " + name)
        table = create[i : create.index("\n];", i)]
        keys |= {"projects.group_" + _slug(m) for m in re.findall(r"group: '([^']+)'", table)}
        for m in re.finditer(r"\{ value: '([^']+)', label: '[^']+'(, iso: '[A-Z]+')? \}", table):
            if m.group(1) != "__custom__" and not m.group(2):
                keys.add(f"projects.{ns}_opt.{_slug(m.group(1))}")
    i = cur.index("const CURRENCY_GROUPS")
    keys |= {"projects.group_" + _slug(m) for m in re.findall(r"group: '([^']+)'", cur[i : cur.index("\n];", i)])}
    keys.add("projects.option_custom")
    presets = (SRC / "features" / "boq" / "presets" / "index.ts").read_text(encoding="utf-8")
    for pid in re.findall(r"^    id: '([^']+)'", presets, re.M):
        keys |= {f"boq.preset_def.{pid}.name", f"boq.preset_def.{pid}.description"}
    return sorted(keys)


def test_option_keys_were_collected():
    keys = _option_keys()
    assert "projects.group_europe" in keys
    assert "projects.region_opt.dach" in keys
    assert "projects.standard_opt.din276" in keys
    assert "boq.preset_def.procurement.name" in keys
    assert len(keys) > 60


@pytest.mark.parametrize("lang", LOCALES)
def test_every_locale_answers_the_computed_option_keys(lang):
    """Group names, region / standard options and preset texts are looked up by
    computed key, which the literal-key orphan guard cannot see."""
    keys = _option_keys()
    # A standard whose label is only a name stays untranslated by design.
    keys = [k for k in keys if k != "projects.standard_opt.untec"]
    have = set(i18n.Bundle(lang).index)
    missing = [k for k in keys if k not in have]
    assert not missing, f"{lang} lacks {len(missing)} keys, e.g. {missing[:5]}"
