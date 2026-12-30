"""Write crates/oe-modules, the crate that links every directory under modules/ into the server.

Cargo cannot discover dependencies, so this does. The result is not committed: adding a
module never touches a file that another module also touches. Run it after adding, removing
or pulling a module; a build with a stale list stops and says so.

It also keeps two committed files up to date: Cargo.lock, and in .github/workflows/rust.yml the
Python files whose change has to start the comparison. A module that reads other Python files
than those of its namesake names them in its Cargo.toml:

    [package.metadata.python]
    reads = ["backend/locales/**"]
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "crates" / "oe-modules"
WORKFLOW = ROOT.parent / ".github" / "workflows" / "rust.yml"
#: Python files that shape the answer of every route.
SHARED = [
    "backend/app/config.py",
    "backend/app/core/audit_log.py",
    "backend/app/core/event_outbox.py",
    "backend/app/core/events.py",
    "backend/app/core/i18n.py",
    "backend/app/core/jwt_keys.py",
    "backend/app/core/module_guard.py",
    "backend/app/core/permission_export.py",
    "backend/app/core/permission_overrides.py",
    "backend/app/core/permissions.py",
    "backend/app/core/registry_export.py",
    "backend/app/dependencies.py",
    "backend/app/main.py",
    "backend/app/middleware/**",
    "backend/tests/unit/test_event_outbox.py",
    "backend/tests/unit/test_permission_export.py",
    "backend/tests/unit/test_registry_export.py",
]

BUILD_RS = """//! Stops the build when modules/ and the generated list disagree.
use std::{fs, path::Path};

fn main() {
    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../modules");
    println!("cargo:rerun-if-changed={}", dir.display());
    let mut found: Vec<String> = fs::read_dir(&dir)
        .expect("rust/modules is readable")
        .filter_map(Result::ok)
        .filter(|entry| entry.path().join("Cargo.toml").is_file())
        .map(|entry| entry.file_name().to_string_lossy().into_owned())
        .collect();
    found.sort();
    #[rustfmt::skip]
    let listed: &[&str] = &[@NAMES@];
    assert!(found == listed, "rust/modules has changed: run `python rust/sync_modules.py`");
}
"""


def write(path: Path, text: str) -> None:
    if not path.is_file() or path.read_text(encoding="utf-8") != text:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def reads(name: str) -> list[str]:
    """The Python files a module names in its Cargo.toml."""
    manifest = tomllib.loads((ROOT / "modules" / name / "Cargo.toml").read_text(encoding="utf-8"))
    return manifest["package"].get("metadata", {}).get("python", {}).get("reads", [])


def watched(names: list[str]) -> list[str]:
    """The Python files the comparison depends on."""
    # A module of core routes has no namesake, and then names what it reads.
    own = [n for n in names if (ROOT.parent / "backend/app/modules" / n).is_dir() or not reads(n)]
    paths = {*SHARED, *(f"backend/app/modules/{name}/**" for name in own)}
    for name in names:
        paths.update(reads(name))
    for path in paths:
        if not (ROOT.parent / path.removesuffix("/**")).exists():
            raise SystemExit(f"{path} does not exist")
    return sorted(paths)


def write_workflow(names: list[str]) -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    start, end = "      # Written by rust/sync_modules.py.\n", "      # End of the written part.\n"
    before, rest = text.split(start)
    _, after = rest.split(end)
    lines = "".join(f'      - "{path}"\n' for path in watched(names))
    write(WORKFLOW, before + start + lines + end + after)


def complete_lock() -> int:
    """Add what a new module needs to Cargo.lock. On CI a lock that is not complete is an error."""
    if "CI" in os.environ:
        return 0
    command = ["cargo", "metadata", "--offline", "--format-version", "1"]
    done = subprocess.run(command, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if done.returncode:
        print(f"Cargo.lock may not be complete, {' '.join(command[:3])} says:\n{done.stderr[-1500:]}", file=sys.stderr)
    return done.returncode


def main() -> int:
    names = sorted(p.parent.name for p in (ROOT / "modules").glob("*/Cargo.toml"))
    for name in names:
        manifest = (ROOT / "modules" / name / "Cargo.toml").read_text(encoding="utf-8")
        wanted = f'name = "oe-mod-{name}"'
        if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or wanted not in manifest:
            print(f"modules/{name}: use the Python module's name for the directory and {wanted}", file=sys.stderr)
            return 1
    deps = "".join(f'oe-mod-{n} = {{ path = "../../modules/{n}" }}\n' for n in names)
    write(
        OUT / "Cargo.toml",
        '[package]\nname = "oe-modules"\nversion.workspace = true\nedition.workspace = true\n'
        "license.workspace = true\npublish.workspace = true\n\n[dependencies]\noe-core.workspace = true\n" + deps,
    )
    calls = "".join(f"        oe_mod_{n}::module(),\n" for n in names)
    write(
        OUT / "src" / "lib.rs",
        "//! Generated by sync_modules.py.\n\n/// Every ported module, by name.\n#[must_use]\n#[rustfmt::skip]\n"
        f"pub fn all() -> Vec<oe_core::Module> {{\n    vec![\n{calls}    ]\n}}\n",
    )
    write(OUT / "build.rs", BUILD_RS.replace("@NAMES@", ", ".join(f'"{n}"' for n in names)))
    write_workflow(names)
    print(f"{len(names)} modules: {', '.join(names)}")
    return complete_lock()


if __name__ == "__main__":
    sys.exit(main())
