#!/usr/bin/env python3
"""Module maturity: guard, evidence matrix and the one module count.

Every ``backend/app/modules/<dir>/manifest.py`` declares ``maturity="stable" |
"beta" | "experimental"``. This script

  --check    fails when a manifest has no (or an invalid) maturity, when the
             generated files are stale, or when README.md / MODULES.md quote a
             module count that is not the generated one
  --write    regenerates ``docs/generated/module-maturity.json`` (the single
             source of the module count and the evidence matrix) and
             ``docs/MODULE_MATURITY.md``
  --suggest  prints the label the evidence suggests for every module, plus the
             borderline ones, for owner review
  --apply-missing  inserts the suggested label into manifests that have none

Evidence is read from the tree, never typed in: route handlers per module, test
files that import the module, test files that call its HTTP prefix, and
browser (e2e / smoke) specs that reference its route.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULES_DIR = ROOT / "backend" / "app" / "modules"
TEST_DIR = ROOT / "backend" / "tests"
E2E_DIRS = [ROOT / "frontend" / p for p in ("e2e", "e2e-match", "playwright", "tests/e2e")]
JSON_OUT = ROOT / "docs" / "generated" / "module-maturity.json"
MD_OUT = ROOT / "docs" / "MODULE_MATURITY.md"
LEVELS = ("stable", "beta", "experimental")

_ENDPOINT = re.compile(r"@\w+\.(?:get|post|put|patch|delete)\(")
_IMPORT = re.compile(r"app\.modules\.([a-z0-9_]+)")
_FROM_IMPORT = re.compile(r"from\s+app\.modules\s+import\s+\(?([^)\n]+)")
_PATH = re.compile(r"app/modules/([a-z0-9_]+)")
_API = re.compile(r"/api/v1/([a-z0-9_-]+)")
_ROUTE = re.compile(r"""["'`](?:/api/v1)?/([a-z0-9][a-z0-9-]*)[/"'`?]""")
_MATURITY = re.compile(r"""^\s*maturity\s*=\s*["']([^"']*)["']""", re.M)
_CATEGORY = re.compile(r"""^\s*category\s*=\s*["']([^"']*)["']""", re.M)
_DISPLAY = re.compile(r"""^\s*display_name\s*=\s*["']([^"']*)["']""", re.M)
_AUTO = re.compile(r"""^\s*auto_install\s*=\s*True""", re.M)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore")


def module_dirs() -> list[str]:
    return sorted(p.parent.name for p in MODULES_DIR.glob("*/manifest.py"))


def collect() -> dict[str, dict]:
    names = module_dirs()
    known = set(names)
    kebab = {n.replace("_", "-"): n for n in names}
    info: dict[str, dict] = {n: {"endpoints": 0, "test_files": 0, "api_test_files": 0, "e2e_specs": 0} for n in names}
    for n in names:
        for f in (MODULES_DIR / n).rglob("*.py"):
            info[n]["endpoints"] += len(_ENDPOINT.findall(_read(f)))
    for f in TEST_DIR.rglob("*.py"):
        text = _read(f)
        hit = {m for m in _IMPORT.findall(text) if m in known}
        hit |= {m for m in _PATH.findall(text) if m in known}
        for line in _FROM_IMPORT.findall(text):
            hit |= {w.strip() for w in re.split(r"[,\s]+", line) if w.strip() in known}
        # test_<module>_*.py names the module it covers, so a module reached only
        # through its HTTP prefix or a helper still gets its own tests counted.
        stem = f.stem[5:] if f.stem.startswith("test_") else ""
        hit |= {m for m in known if len(m) >= 4 and (stem == m or stem.startswith(m + "_"))}
        parts = f.relative_to(TEST_DIR).parts
        if len(parts) > 2 and parts[0] == "modules" and parts[1] in known:
            hit.add(parts[1])
        for m in hit:
            info[m]["test_files"] += 1
        api = {kebab.get(a.replace("_", "-")) for a in _API.findall(text)} - {None}
        for m in api:
            info[m]["api_test_files"] += 1
    for d in E2E_DIRS:
        for f in d.rglob("*.ts") if d.is_dir() else []:
            hit = {kebab[r] for r in _ROUTE.findall(_read(f)) if r in kebab}
            for m in hit:
                info[m]["e2e_specs"] += 1
    return info


def manifest_facts(name: str) -> dict:
    text = _read(MODULES_DIR / name / "manifest.py")
    m = _MATURITY.search(text)
    c = _CATEGORY.search(text)
    d = _DISPLAY.search(text)
    return {
        "display_name": d.group(1) if d else name,
        "maturity": m.group(1) if m else None,
        "category": c.group(1) if c else "core",
        "auto_install": bool(_AUTO.search(text)),
    }


# Owner decision: modules promoted to stable on the strength of their test depth (validator
# conformance, pack rule tests) even though they expose few or no routes of their own.
OWNER_STABLE = frozenset({"einvoice", "us_pack", "dach_pack", "uk_pack", "measurement", "reconciliation", "takeoff"})


def suggest(ev: dict, facts: dict, name: str = "") -> tuple[str, bool]:
    """Return (label, borderline).

    Floor: three or more test files that import the module make it at least beta.
    Stable: a core module with API-level tests, a browser spec and five or more test files,
    or one the owner promoted (OWNER_STABLE).
    """
    ep, tf, api, e2e = (
        ev["endpoints"],
        ev["test_files"],
        ev["api_test_files"],
        ev["e2e_specs"],
    )
    core = facts["category"] == "core" or facts["auto_install"]
    if name in OWNER_STABLE:
        return "stable", True
    if core and tf >= 5 and api >= 1 and e2e >= 1:
        return "stable", False
    if tf >= 3 or (tf >= 1 and ep > 10):
        return "beta", tf < 5
    return "experimental", tf >= 1


def build(info: dict | None = None) -> dict:
    info = info if info is not None else collect()
    rows = []
    for n in module_dirs():
        f = manifest_facts(n)
        rows.append({"module": n, **f, **info[n]})
    counts = {lv: sum(1 for r in rows if r["maturity"] == lv) for lv in LEVELS}
    return {
        "module_count": len(rows),
        "maturity_counts": counts,
        "verified_by_running": sum(1 for r in rows if r["e2e_specs"] > 0),
        "api_tested": sum(1 for r in rows if r["api_test_files"] > 0),
        "modules": rows,
    }


def render_json(data: dict) -> str:
    return json.dumps(data, indent=1, ensure_ascii=False) + "\n"


CATALOGUE_FILE = ROOT / "MODULES.md"
_CAT_START = "<!-- modules:start (generated by scripts/module_maturity.py --write) -->"
_CAT_END = "<!-- modules:end -->"
_CAT_BLOCK = re.compile(re.escape(_CAT_START) + r".*?" + re.escape(_CAT_END), re.S)


def render_catalogue(data: dict) -> str:
    """Every module that loads, one line each, grouped by manifest category."""
    out = [_CAT_START, "", f"### Every module ({data['module_count']})", ""]
    out.append(
        "The complete list, generated from the manifests: display name, backend folder and release maturity "
        "(see [docs/MODULE_MATURITY.md](docs/MODULE_MATURITY.md))."
    )
    by_cat: dict[str, list[dict]] = {}
    for r in data["modules"]:
        by_cat.setdefault(r["category"], []).append(r)
    for cat in sorted(by_cat):
        out += ["", f"**{cat}** ({len(by_cat[cat])})", ""]
        out += [f"- {r['display_name']} `{r['module']}` - {r['maturity']}" for r in by_cat[cat]]
    out += ["", _CAT_END]
    return "\n".join(out)


def render_md(data: dict) -> str:
    c = data["maturity_counts"]
    out = [
        "# Module maturity and verification matrix",
        "",
        "Generated by `python scripts/module_maturity.py --write`; do not edit by hand.",
        "",
        f"**{data['module_count']} modules** (every directory under `backend/app/modules/` with a",
        f"`manifest.py`): {c['stable']} stable, {c['beta']} beta, {c['experimental']} experimental.",
        f"{data['api_tested']} have API-level tests, {data['verified_by_running']} are referenced by a",
        "browser (e2e / smoke) spec.",
        "",
        "- **stable**: shipped, covered by API tests and a browser spec; breaking changes follow semver.",
        "- **beta**: works and is tested, but coverage or the surface is still moving.",
        "- **experimental**: thin or lightly tested; shown like any other, carrying this label.",
        "",
        "Evidence columns are counted from the tree: route handlers, test files importing the module,",
        "test files calling `/api/v1/<module>`, browser specs naming its route.",
        "",
        "| Module | Maturity | Endpoints | Test files | API tests | Browser specs |",
        "|---|---|---:|---:|---:|---:|",
    ]
    order = {lv: i for i, lv in enumerate(LEVELS)}
    for r in sorted(data["modules"], key=lambda r: (order.get(r["maturity"], 9), r["module"])):
        out.append(
            f"| `{r['module']}` | {r['maturity']} | {r['endpoints']} | {r['test_files']} "
            f"| {r['api_test_files']} | {r['e2e_specs']} |"
        )
    return "\n".join(out) + "\n"


CLAIM_FILES = [
    "README.md",
    "MODULES.md",
    "backend/pyproject.toml",
    "CONTRIBUTING.md",
    "DEVELOPING.md",
    "llms.txt",
    "docs/README.md",
    "docs/api/README.md",
    "docs/architecture/OVERVIEW.md",
]
_CLAIMS = [
    re.compile(r"\b(\d{3})\+?\*{0,2}\s+(?:backend\s+)?(?:auto-discovered\s+)?modules", re.I),
    re.compile(r"All (\d{3})\+? [Mm]odules"),
    re.compile(r"<b>(\d{3})\+?</b><br/><sub>modules"),
]


def count_claims(count: int) -> list[str]:
    """Every three-digit module count quoted in the docs must be the generated one, exactly."""
    bad = []
    for rel in CLAIM_FILES:
        path = ROOT / rel
        if not path.exists():
            continue
        text = _read(path)
        for rx in _CLAIMS:
            for m in rx.finditer(text):
                if int(m.group(1)) != count or m.group(0).replace("**", "").count("+"):
                    bad.append(f"{rel}: '{m.group(0)}' is not the generated count {count}")
    return bad


WIZARD_FILE = ROOT / "frontend" / "src" / "features" / "modules" / "wizardMaturity.tsx"
_WIZARD_ROW = re.compile(r"""^\s*(\w+):\s*\{\s*module:\s*(?:'(\w+)'|null),\s*maturity:\s*'(\w+)'\s*\},""", re.M)


def wizard_problems() -> list[str]:
    """A wizard backed by a module wears that module's label; a front-end-only one just has a valid label."""
    if not WIZARD_FILE.exists():
        return []
    out = []
    for wid, mod, mat in _WIZARD_ROW.findall(_read(WIZARD_FILE)):
        if mat not in LEVELS:
            out.append(f"wizard {wid}: invalid maturity {mat!r}")
        elif mod:
            have = manifest_facts(mod)["maturity"] if (MODULES_DIR / mod / "manifest.py").exists() else None
            if have is None:
                out.append(f"wizard {wid}: backing module {mod!r} has no manifest")
            elif have != mat:
                out.append(f"wizard {wid}: labelled {mat} but module {mod} is {have}")
    return out


def check() -> list[str]:
    problems: list[str] = []
    for n in module_dirs():
        mat = manifest_facts(n)["maturity"]
        if mat is None:
            problems.append(f"{n}: manifest declares no maturity (stable | beta | experimental)")
        elif mat not in LEVELS:
            problems.append(f"{n}: invalid maturity {mat!r}")
    if problems:
        return problems
    info = collect()
    for n in module_dirs():
        want, _b = suggest(info[n], manifest_facts(n), n)
        have = manifest_facts(n)["maturity"]
        if have != want:
            problems.append(
                f"{n}: declares {have} but the evidence rule gives {want}; "
                "run scripts/module_maturity.py --relabel, or change the rule"
            )
    problems += wizard_problems()
    data = build(info)
    if not JSON_OUT.exists() or _read(JSON_OUT).replace("\r\n", "\n") != render_json(data):
        problems.append("docs/generated/module-maturity.json is stale: run scripts/module_maturity.py --write")
    if not MD_OUT.exists() or _read(MD_OUT).replace("\r\n", "\n") != render_md(data):
        problems.append("docs/MODULE_MATURITY.md is stale: run scripts/module_maturity.py --write")
    problems += count_claims(data["module_count"])
    cat = _read(CATALOGUE_FILE).replace("\r\n", "\n")
    m = _CAT_BLOCK.search(cat)
    if not m or m.group(0) != render_catalogue(data):
        problems.append("MODULES.md module list is stale: run scripts/module_maturity.py --write")
    return problems


def write() -> None:
    data = build()
    JSON_OUT.parent.mkdir(parents=True, exist_ok=True)
    JSON_OUT.write_text(render_json(data), encoding="utf-8", newline="\n")
    MD_OUT.write_text(render_md(data), encoding="utf-8", newline="\n")
    cat = _read(CATALOGUE_FILE).replace("\r\n", "\n")
    block = render_catalogue(data)
    if _CAT_BLOCK.search(cat):
        cat = _CAT_BLOCK.sub(lambda _m: block, cat, count=1)
    else:
        cat = cat.replace("\n---\n\n## 2. What is a module?", f"\n{block}\n\n---\n\n## 2. What is a module?", 1)
    CATALOGUE_FILE.write_text(cat, encoding="utf-8", newline="\n")
    print(f"{data['module_count']} modules; {data['maturity_counts']}")


def suggestions() -> list[tuple[str, str, bool, dict]]:
    info = collect()
    res = []
    for n in module_dirs():
        label, border = suggest(info[n], manifest_facts(n), n)
        res.append((n, label, border, info[n]))
    return res


_MATURITY_LINE = re.compile(r"""maturity\s*=\s*["'][^"']*["']""")
_NAME_LINE = re.compile(r"(ModuleManifest\(\s*\n)(\s*)(name=[^\n]*\n)")


def apply_missing() -> int:
    done = 0
    for n, label, _b, _ev in suggestions():
        p = MODULES_DIR / n / "manifest.py"
        text = _read(p)
        if _MATURITY.search(text):
            continue
        new, k = _NAME_LINE.subn(
            lambda m: f'{m.group(1)}{m.group(2)}{m.group(3)}{m.group(2)}maturity="{label}",\n',
            text,
            count=1,
        )
        if k != 1:
            print(f"cannot patch {n}", file=sys.stderr)
            continue
        p.write_text(new, encoding="utf-8", newline="")
        done += 1
    return done


def relabel() -> int:
    """Overwrite every declared label with the evidence suggestion (a one-off reset)."""
    done = 0
    for n, label, _b, _ev in suggestions():
        p = MODULES_DIR / n / "manifest.py"
        text = _read(p)
        new = _MATURITY_LINE.sub(f'maturity="{label}"', text, count=1)
        if new != text:
            p.write_text(new, encoding="utf-8", newline="")
            done += 1
    return done


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    for f in ("check", "write", "suggest", "apply-missing", "relabel"):
        g.add_argument(f"--{f}", action="store_true")
    a = ap.parse_args()
    if a.write:
        write()
    elif a.suggest:
        for n, label, b, ev in suggestions():
            print(f"{n}\t{label}\t{'BORDERLINE' if b else ''}\t{ev}")
    elif a.relabel:
        print(f"relabelled {relabel()} manifests")
    elif a.apply_missing:
        print(f"patched {apply_missing()} manifests")
    else:
        problems = check()
        for p in problems:
            print(p)
        return 1 if problems else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
