"""Check every shipped pack against the common pack contract and print the gaps.

Usage: python scripts/pack_contract.py [--json] [--strict]
--strict exits 1 when a pack misses a REQUIRED field (the guard test uses the same check).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
PACKS = REPO / "packs"
SEED_DIR = REPO / "backend" / "app" / "modules" / "i18n_foundation" / "seed_data"
sys.path.insert(0, str(REPO / "backend"))

# Fields every pack must declare. Country packs also need a country and a unit system.
REQUIRED = ("slug", "pack_type", "default_locale", "default_currency", "description")
# Countries whose VAT rate needs a person's decision (see test_every_pack_installs).
VAT_PENDING: set[str] = set()
# Declared or resolved by core for the pack's country; reported, not yet required.
RECOMMENDED = (
    "vat",
    "number_style",
    "currency_decimals",
    "working_week",
    "validation_rule_sets",
    "demo_template_ids",
    "onboarding_script_path",
)


def _manifest_files() -> list[pathlib.Path]:
    out = []
    for d in sorted(p for p in PACKS.iterdir() if p.is_dir()):
        if (d / "DEPRECATED.txt").exists():
            continue
        out.extend(sorted(d.glob("src/*/manifest.py")))
    return out


def load(path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(f"_pack_{path.parent.name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.MANIFEST


def _seeded_vat_countries() -> set[str]:
    return _seed_countries("tax_configurations.json")


def _seed_countries(name: str) -> set[str]:
    # Read the seed file directly: the seed module imports the ORM, which needs a database.
    rows = json.loads((SEED_DIR / name).read_text(encoding="utf-8"))
    return {str(r.get("country_code") or "").upper() for r in rows}


def _resolved(country: str | None, currency: str) -> dict[str, bool]:
    from app.core import regional_format

    res = {"number_style": bool(country) and regional_format.style_for_country(country) is not None}
    try:
        res["vat"] = (country or "") in _seeded_vat_countries()
    except Exception:  # registry shape moved: report unresolved rather than missing
        res["vat"] = None
    try:
        from babel.numbers import get_currency_precision

        res["currency_decimals"] = get_currency_precision(currency) is not None
    except Exception:
        res["currency_decimals"] = None
    try:
        from app.core import calendar

        res["working_week"] = (country or "") in calendar._WORKING_WEEK or (country or "") in _seed_countries(
            "work_calendars.json"
        )
    except Exception:
        res["working_week"] = None
    return res


def _flagship_demos() -> dict[str, str]:
    # The installer gives a pack its flagship demo even when the manifest pins none.
    import ast

    tree = ast.parse((REPO / "backend/app/core/demo_projects.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "PACK_DEMO_PROJECT":
            return ast.literal_eval(node.value)
    return {}


def _units_from_core(country: str | None) -> str | None:
    from app.core.regional_packs import resolve_measurement_system

    return resolve_measurement_system(country_code=country)


def check(m) -> dict:
    md = m.metadata or {}
    is_country = str(getattr(m.pack_type, "value", m.pack_type)) == "country"
    missing = [f for f in REQUIRED if not getattr(m, f, None)]
    country = (md.get("country") or "").upper() or None
    units = md.get("measurement_system") or _units_from_core(country)
    if is_country:
        missing += [] if country else ["metadata.country"]
        missing += [] if units else ["measurement_system (metadata or regional pack)"]
    res = _resolved(country, m.default_currency)
    if is_country:
        missing += [] if res["number_style"] else ["COUNTRY_DEFAULTS row (date/number format)"]
        missing += [] if (res["vat"] or country in VAT_PENDING) else ["VAT rows in tax seed"]
        missing += [] if res["working_week"] else ["working week / holiday calendar"]
        missing += [] if m.onboarding_script_path else ["onboarding_script_path"]
    gaps = [k for k in ("vat", "number_style", "currency_decimals", "working_week") if res.get(k) is False]
    gaps += [f for f in ("validation_rule_sets", "onboarding_script_path") if not getattr(m, f, None)]
    if not m.demo_template_ids and m.slug not in _flagship_demos():
        gaps.append("demo_template_ids")
    return {
        "slug": m.slug,
        "type": str(getattr(m.pack_type, "value", m.pack_type)),
        "country": country,
        "currency": m.default_currency,
        "locale": m.default_locale,
        "units": units,
        "missing_required": missing,
        "gaps": gaps,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true")
    a = ap.parse_args()
    rows = [check(load(p)) for p in _manifest_files()]
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    else:
        for r in rows:
            print(
                f"{r['slug']:24} {r['type']:9} {r['country'] or '-':3} {r['currency']} {r['locale']:6} "
                f"{r['units'] or '-':9} REQ-MISSING={r['missing_required']} GAPS={r['gaps']}"
            )
    bad = [r["slug"] for r in rows if r["missing_required"]]
    return 1 if (a.strict and bad) else 0


if __name__ == "__main__":
    raise SystemExit(main())
