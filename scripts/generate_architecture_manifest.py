#!/usr/bin/env python3
"""‌⁠‍Generate architecture_manifest.json by scanning backend modules and frontend features.

This script uses ONLY the Python standard library (ast, pathlib, re, json, os)
to introspect the codebase and produce a machine-readable manifest that describes:

- Backend modules (from backend/app/modules/)
- SQLAlchemy models with columns, foreign keys, and relationships
- FastAPI routes with HTTP methods, paths, and schema references
- Pydantic schemas with typed fields
- Cross-module import dependency graph
- Frontend feature folder mapping

Usage:
    python scripts/generate_architecture_manifest.py [--root /path/to/repo]

Output:
    frontend/src/features/architecture/architecture_manifest.json
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Utility helpers
# ---------------------------------------------------------------------------


def _safe_parse(filepath: Path, source: str | None = None) -> ast.Module | None:
    """‌⁠‍Parse a Python file into an AST, returning None on failure."""
    try:
        if source is None:
            source = filepath.read_text(encoding="utf-8", errors="replace")
        return ast.parse(source, filename=str(filepath))
    except (SyntaxError, UnicodeDecodeError, OSError) as exc:
        print(f"  [WARN] Could not parse {filepath}: {exc}")
        return None


def _unparse_annotation(node: ast.expr | None) -> str:
    """‌⁠‍Best-effort conversion of a type annotation AST node to a string."""
    if node is None:
        return "Any"
    try:
        return ast.unparse(node)
    except Exception:
        return "?"


def _extract_string_kwarg(call_node: ast.Call, kwarg_name: str) -> str | None:
    """Extract a string-valued keyword argument from a Call node."""
    for kw in call_node.keywords:
        if kw.arg == kwarg_name and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
            return kw.value.value
    return None


def _extract_list_kwarg(call_node: ast.Call, kwarg_name: str) -> list[str]:
    """Extract a list-of-strings keyword argument from a Call node."""
    for kw in call_node.keywords:
        if kw.arg == kwarg_name and isinstance(kw.value, ast.List):
            return [elt.value for elt in kw.value.elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str)]
    return []


def _extract_bool_kwarg(call_node: ast.Call, kwarg_name: str) -> bool | None:
    """Extract a bool keyword argument from a Call node."""
    for kw in call_node.keywords:
        if kw.arg == kwarg_name and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, bool):
            return kw.value.value
    return None


# ---------------------------------------------------------------------------
# 1. Module manifest scanning
# ---------------------------------------------------------------------------


def scan_module_manifest(manifest_path: Path) -> dict[str, Any]:
    """Parse a manifest.py and extract ModuleManifest(...) keyword arguments."""
    tree = _safe_parse(manifest_path)
    if tree is None:
        return {}

    result: dict[str, Any] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        # Match: ModuleManifest(...)
        func = node.func
        name_matches = (isinstance(func, ast.Name) and func.id == "ModuleManifest") or (
            isinstance(func, ast.Attribute) and func.attr == "ModuleManifest"
        )
        if not name_matches:
            continue

        result["name"] = _extract_string_kwarg(node, "name") or ""
        result["version"] = _extract_string_kwarg(node, "version") or ""
        result["display_name"] = _extract_string_kwarg(node, "display_name") or ""
        result["description"] = _extract_string_kwarg(node, "description") or ""
        result["author"] = _extract_string_kwarg(node, "author") or ""
        result["category"] = _extract_string_kwarg(node, "category") or "core"
        result["depends"] = _extract_list_kwarg(node, "depends")
        result["auto_install"] = _extract_bool_kwarg(node, "auto_install")
        result["enabled"] = _extract_bool_kwarg(node, "enabled")
        break

    return result


# ---------------------------------------------------------------------------
# 2. SQLAlchemy model extraction
# ---------------------------------------------------------------------------


def _is_mapped_column_call(node: ast.expr) -> bool:
    """Check if node is a call to mapped_column(...)."""
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name) and func.id == "mapped_column":
            return True
        if isinstance(func, ast.Attribute) and func.attr == "mapped_column":
            return True
    return False


def _extract_column_info(assign_node: ast.AnnAssign) -> dict[str, Any] | None:
    """Extract column metadata from an annotated assignment with mapped_column(...)."""
    if assign_node.value is None or not _is_mapped_column_call(assign_node.value):
        return None
    if not isinstance(assign_node.target, ast.Name):
        return None

    col_name = assign_node.target.id
    call = assign_node.value
    annotation_str = _unparse_annotation(assign_node.annotation)

    # Determine SQL type from positional args (e.g., String(255), Integer, JSON)
    sql_type = None
    for arg in call.args:
        if isinstance(arg, ast.Name):
            sql_type = arg.id
            break
        if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name):
            sql_type = arg.func.id
            break
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            # e.g., mapped_column("metadata", JSON, ...)
            continue
        if isinstance(arg, ast.Attribute):
            sql_type = arg.attr
            break

    # Nullable
    nullable = None
    for kw in call.keywords:
        if kw.arg == "nullable" and isinstance(kw.value, ast.Constant):
            nullable = kw.value.value

    # Foreign key
    fk_target = None
    for arg in call.args:
        if isinstance(arg, ast.Call):
            func = arg.func
            is_fk = (isinstance(func, ast.Name) and func.id == "ForeignKey") or (
                isinstance(func, ast.Attribute) and func.attr == "ForeignKey"
            )
            if is_fk and arg.args and isinstance(arg.args[0], ast.Constant):
                fk_target = arg.args[0].value

    info: dict[str, Any] = {
        "name": col_name,
        "annotation": annotation_str,
    }
    if sql_type:
        info["sql_type"] = sql_type
    if nullable is not None:
        info["nullable"] = nullable
    if fk_target:
        info["is_fk"] = True
        info["fk_target"] = fk_target

    return info


def _extract_relationship_info(assign_node: ast.AnnAssign) -> dict[str, Any] | None:
    """Extract relationship metadata from an annotated assignment with relationship(...)."""
    if assign_node.value is None:
        return None
    if not isinstance(assign_node.value, ast.Call):
        return None

    func = assign_node.value.func
    is_rel = (isinstance(func, ast.Name) and func.id == "relationship") or (
        isinstance(func, ast.Attribute) and func.attr == "relationship"
    )
    if not is_rel:
        return None
    if not isinstance(assign_node.target, ast.Name):
        return None

    rel_name = assign_node.target.id
    annotation_str = _unparse_annotation(assign_node.annotation)

    # Try to extract target model from annotation (e.g., Mapped[list["Position"]])
    target_model = None
    # Pattern: strip Mapped[], list[], Optional[], quotes
    match = re.search(r'"(\w+)"', annotation_str)
    if match:
        target_model = match.group(1)
    elif re.search(r"Mapped\[(\w+)\]", annotation_str):
        target_model = re.search(r"Mapped\[(\w+)\]", annotation_str).group(1)

    # Determine type: list -> one-to-many, single -> many-to-one
    rel_type = "one-to-many" if "list" in annotation_str.lower() else "many-to-one"

    # Check back_populates
    back_populates = _extract_string_kwarg(assign_node.value, "back_populates")

    info: dict[str, Any] = {
        "name": rel_name,
        "type": rel_type,
        "annotation": annotation_str,
    }
    if target_model:
        info["target_model"] = target_model
    if back_populates:
        info["back_populates"] = back_populates

    return info


def scan_models(models_path: Path) -> list[dict[str, Any]]:
    """Parse models.py and extract SQLAlchemy model definitions."""
    tree = _safe_parse(models_path)
    if tree is None:
        return []

    models: list[dict[str, Any]] = []

    for node in ast.iter_child_nodes(tree):
        if not isinstance(node, ast.ClassDef):
            continue

        # Check if it inherits from Base (or similar)
        base_names = []
        for base in node.bases:
            if isinstance(base, ast.Name):
                base_names.append(base.id)
            elif isinstance(base, ast.Attribute):
                base_names.append(base.attr)

        if "Base" not in base_names:
            continue

        model_info: dict[str, Any] = {
            "class_name": node.name,
            "tablename": None,
            "docstring": ast.get_docstring(node) or "",
            "columns": [],
            "relationships": [],
        }

        # Extract __tablename__
        for item in node.body:
            if isinstance(item, ast.Assign):
                for target in item.targets:
                    if isinstance(target, ast.Name) and target.id == "__tablename__":
                        if isinstance(item.value, ast.Constant):
                            model_info["tablename"] = item.value.value

        # Extract columns and relationships
        for item in node.body:
            if not isinstance(item, ast.AnnAssign):
                continue

            col = _extract_column_info(item)
            if col:
                model_info["columns"].append(col)
                continue

            rel = _extract_relationship_info(item)
            if rel:
                model_info["relationships"].append(rel)

        models.append(model_info)

    return models


# ---------------------------------------------------------------------------
# 3. FastAPI route extraction
# ---------------------------------------------------------------------------

_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


def _is_router_decorator(decorator: ast.expr) -> dict[str, Any] | None:
    """If the decorator is router.get("/path", ...) return method+path, else None."""
    if not isinstance(decorator, ast.Call):
        return None
    func = decorator.func
    if not isinstance(func, ast.Attribute):
        return None
    method = func.attr.lower()
    if method not in _HTTP_METHODS:
        return None

    path = None
    if decorator.args and isinstance(decorator.args[0], ast.Constant):
        path = decorator.args[0].value

    # Extract response_model / response schema from keywords
    response_model = None
    for kw in decorator.keywords:
        if kw.arg == "response_model":
            response_model = _unparse_annotation(kw.value)

    return {
        "method": method.upper(),
        "path": path or "/",
        "response_model": response_model,
    }


def scan_routes(router_path: Path) -> list[dict[str, Any]]:
    """Parse router.py and extract FastAPI route definitions."""
    tree = _safe_parse(router_path)
    if tree is None:
        return []

    routes: list[dict[str, Any]] = []

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue

        for decorator in node.decorator_list:
            info = _is_router_decorator(decorator)
            if info is None:
                continue

            route_entry: dict[str, Any] = {
                "method": info["method"],
                "path": info["path"],
                "handler": node.name,
            }
            if info.get("response_model"):
                route_entry["response_model"] = info["response_model"]

            # Try to extract request body schema from function parameters
            request_schema = None
            for arg in node.args.args:
                ann = arg.annotation
                if ann is None:
                    continue
                ann_str = _unparse_annotation(ann)
                # Skip dependency-injection params (Session, CurrentUser, etc.)
                if any(
                    skip in ann_str
                    for skip in [
                        "Session",
                        "Depends",
                        "CurrentUser",
                        "UUID",
                        "str",
                        "int",
                        "float",
                        "bool",
                        "Query",
                        "Path",
                    ]
                ):
                    continue
                # Likely a Pydantic schema
                request_schema = ann_str
                break

            if request_schema:
                route_entry["request_schema"] = request_schema

            routes.append(route_entry)
            break  # Only first matching decorator per function

    return routes


# ---------------------------------------------------------------------------
# 4. Pydantic schema extraction
# ---------------------------------------------------------------------------

_PYDANTIC_BASES = {
    "BaseModel",
    "BaseSchema",
    "BaseCreate",
    "BaseUpdate",
    "BaseResponse",
}


def scan_schemas(schemas_path: Path) -> list[dict[str, Any]]:
    """Parse schemas.py and extract Pydantic model definitions."""
    tree = _safe_parse(schemas_path)
    if tree is None:
        return []

    schemas: list[dict[str, Any]] = []

    for node in ast.iter_child_nodes(tree):
        if not isinstance(node, ast.ClassDef):
            continue

        # Check if it inherits from BaseModel or similar
        base_names = []
        for base in node.bases:
            if isinstance(base, ast.Name):
                base_names.append(base.id)
            elif isinstance(base, ast.Attribute):
                base_names.append(base.attr)

        # Accept any class that inherits from a known Pydantic base or from
        # another class (which is likely also a schema in the same file).
        # We'll be liberal: include any class with typed fields.
        is_pydantic = bool(set(base_names) & _PYDANTIC_BASES) or bool(base_names)
        if not is_pydantic:
            continue

        schema_info: dict[str, Any] = {
            "class_name": node.name,
            "bases": base_names,
            "docstring": ast.get_docstring(node) or "",
            "fields": [],
        }

        for item in node.body:
            if not isinstance(item, ast.AnnAssign):
                continue
            if not isinstance(item.target, ast.Name):
                continue
            # Skip model_config and similar class-level config
            if item.target.id.startswith("model_") or item.target.id.startswith("_"):
                continue

            field_info: dict[str, Any] = {
                "name": item.target.id,
                "type": _unparse_annotation(item.annotation),
            }

            # Check for Field(...) default
            if item.value and isinstance(item.value, ast.Call):
                func = item.value.func
                is_field = (isinstance(func, ast.Name) and func.id == "Field") or (
                    isinstance(func, ast.Attribute) and func.attr == "Field"
                )
                if is_field:
                    desc = _extract_string_kwarg(item.value, "description")
                    if desc:
                        field_info["description"] = desc
            elif item.value and isinstance(item.value, ast.Constant):
                field_info["default"] = repr(item.value.value)

            schema_info["fields"].append(field_info)

        schemas.append(schema_info)

    return schemas


# ---------------------------------------------------------------------------
# 5. Cross-module import dependency graph
# ---------------------------------------------------------------------------


def scan_imports(module_dir: Path, modules_root: Path) -> list[str]:
    """Scan all .py files in a module directory for imports from other modules."""
    # Determine the import prefix for the modules root
    # e.g., "app.modules."
    deps: set[str] = set()
    this_module = module_dir.name

    for py_file in module_dir.rglob("*.py"):
        try:
            source = py_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            source = None
        tree = _safe_parse(py_file, source)
        if tree is None or source is None:
            continue
        # An import of app.modules.X needs that literal text in the source, so
        # the (slow) full AST walk is skipped for the large majority of files.
        if "app.modules" not in source:
            continue

        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                match = re.match(r"app\.modules\.(\w+)", node.module)
                if match and match.group(1) != this_module:
                    deps.add(match.group(1))
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    match = re.match(r"app\.modules\.(\w+)", alias.name)
                    if match and match.group(1) != this_module:
                        deps.add(match.group(1))

    return sorted(deps)


# ---------------------------------------------------------------------------
# 6. Frontend feature scanning
# ---------------------------------------------------------------------------


def scan_frontend_features(features_dir: Path) -> list[dict[str, Any]]:
    """List feature directories under frontend/src/features/.

    Only the name is recorded. File counts change with every added test or
    component and are not structure, so they live in ``volatile_stats``.
    """
    if not features_dir.is_dir():
        return []
    return [
        {"name": entry.name}
        for entry in sorted(features_dir.iterdir())
        if entry.is_dir() and not entry.name.startswith(".")
    ]


def scan_frontend_counts(features_dir: Path) -> dict[str, int]:
    """Count TypeScript files per run; volatile, never committed."""
    if not features_dir.is_dir():
        return {"frontend_ts_files": 0}
    total = 0
    for _, _, names in os.walk(features_dir):
        total += sum(1 for n in names if n.endswith((".ts", ".tsx")))
    return {"frontend_ts_files": total}


# ---------------------------------------------------------------------------
# Main orchestrator
# ---------------------------------------------------------------------------


def generate_manifest(root: Path) -> dict[str, Any]:
    """Generate the full architecture manifest dictionary."""
    backend_modules_dir = root / "backend" / "app" / "modules"
    frontend_features_dir = root / "frontend" / "src" / "features"

    if not backend_modules_dir.is_dir():
        print(f"ERROR: Backend modules directory not found: {backend_modules_dir}")
        sys.exit(1)

    manifest: dict[str, Any] = {
        "_meta": {
            "generator": "generate_architecture_manifest.py",
            "description": "Auto-generated architecture manifest for OpenConstructionERP",
            "version": "1.0.0",
        },
        "modules": [],
        "frontend_features": [],
        "dependency_graph": {},
    }

    # ── Scan backend modules ────────────────────────────────────────────

    module_dirs = sorted(
        d
        for d in backend_modules_dir.iterdir()
        if d.is_dir() and not d.name.startswith("_") and d.name != "__pycache__"
    )

    print(f"\nScanning {len(module_dirs)} backend modules...")

    for module_dir in module_dirs:
        module_id = module_dir.name
        print(f"  [{module_id}]", end="")

        py_files = sorted(
            str(f.relative_to(module_dir)).replace("\\", "/")
            for f in module_dir.rglob("*.py")
            if f.name != "__pycache__" and "__pycache__" not in str(f)
        )

        module_entry: dict[str, Any] = {
            "module_id": module_id,
            "module_label": module_id.replace("_", " ").title(),
            "module_category": "core",
            "files": py_files,
            "manifest": None,
            "models": [],
            "routes": [],
            "schemas": [],
            "import_dependencies": [],
        }

        # Manifest
        manifest_path = module_dir / "manifest.py"
        if manifest_path.is_file():
            mdata = scan_module_manifest(manifest_path)
            if mdata:
                module_entry["manifest"] = mdata
                module_entry["module_label"] = mdata.get("display_name") or module_entry["module_label"]
                module_entry["module_category"] = mdata.get("category") or "core"

        # Models
        models_path = module_dir / "models.py"
        if models_path.is_file():
            models = scan_models(models_path)
            module_entry["models"] = models

        # Routes
        router_path = module_dir / "router.py"
        if router_path.is_file():
            routes = scan_routes(router_path)
            module_entry["routes"] = routes

        # Schemas
        schemas_path = module_dir / "schemas.py"
        if schemas_path.is_file():
            schemas = scan_schemas(schemas_path)
            module_entry["schemas"] = schemas

        # Import dependencies
        import_deps = scan_imports(module_dir, backend_modules_dir)
        module_entry["import_dependencies"] = import_deps

        # Print inline summary
        parts = []
        if module_entry["models"]:
            parts.append(f"{len(module_entry['models'])} models")
        if module_entry["routes"]:
            parts.append(f"{len(module_entry['routes'])} routes")
        if module_entry["schemas"]:
            parts.append(f"{len(module_entry['schemas'])} schemas")
        if import_deps:
            parts.append(f"deps: {', '.join(import_deps)}")
        summary = f" — {', '.join(parts)}" if parts else " — (empty)"
        print(summary)

        manifest["modules"].append(module_entry)

    # ── Dependency graph (module_id -> [dep_module_ids]) ────────────────
    dep_graph: dict[str, list[str]] = {}
    for mod in manifest["modules"]:
        # Combine manifest depends + import dependencies
        declared_deps = []
        if mod["manifest"] and mod["manifest"].get("depends"):
            # Convert oe_projects -> projects
            declared_deps = [d.replace("oe_", "") for d in mod["manifest"]["depends"]]
        import_deps = mod["import_dependencies"]
        combined = sorted(set(declared_deps) | set(import_deps))
        dep_graph[mod["module_id"]] = combined

    manifest["dependency_graph"] = dep_graph

    # ── Frontend features ───────────────────────────────────────────────
    print("\nScanning frontend features...")
    frontend_features = scan_frontend_features(frontend_features_dir)
    manifest["frontend_features"] = frontend_features

    # ── Frontend-to-backend mapping ─────────────────────────────────────
    backend_module_ids = {m["module_id"] for m in manifest["modules"]}
    frontend_mapping: dict[str, str | None] = {}
    for feat in frontend_features:
        # Normalize: cad-explorer -> cad, etc.
        normalized = feat["name"].replace("-", "_")
        if normalized in backend_module_ids:
            frontend_mapping[feat["name"]] = normalized
        else:
            # Try partial match. Iterate SORTED, not over the set itself.
            # Four features match more than one module today - auth matches
            # authority_submission and review_authority, bim matches bim_hub,
            # bim_requirements and bimlv, field matches field_diary, field_time
            # and fieldreports, inbound matches inbound_capture and
            # inbound_email - and this loop takes the first hit. Python
            # randomises string hashing per process, so iterating the set
            # handed those four a different answer on every run, from the same
            # inputs. Both rolls are on record in this repository's own files,
            # which is how the defect was caught rather than argued: the
            # manifest committed in June carries field -> field_diary, and a
            # regeneration run while this comment was being written produced
            # field -> field_time. Same generator, same three candidate
            # modules, different answer. Nothing between the two runs changed
            # except the hash seed the interpreter chose at startup.
            #
            # The statistics are blind to it. frontend_backend_mapped counts
            # how many features matched SOMETHING, and all four match either
            # way, so the count sits at the same number while the values move
            # underneath it. A check comparing only statistics would stay green
            # over this forever.
            #
            # Alphabetically first is arbitrary but stable, which is the whole
            # requirement here. Picking a BETTER match among the candidates is
            # a separate question and not one this line should answer quietly.
            matched = None
            for mid in sorted(backend_module_ids):
                if mid in normalized or normalized in mid:
                    matched = mid
                    break
            frontend_mapping[feat["name"]] = matched

    manifest["frontend_backend_mapping"] = frontend_mapping
    print(f"  {len(frontend_features)} frontend features found")
    mapped_count = sum(1 for v in frontend_mapping.values() if v is not None)
    print(f"  {mapped_count} mapped to backend modules")

    return manifest


def volatile_stats(manifest: dict[str, Any], root: Path) -> dict[str, int]:
    """Counters derived from the manifest plus tree-wide file counts.

    None of this is committed: every merge moves it, which used to make every
    open pull request fail the guard. The page and the API derive the same
    totals from the manifest when they render; CI uploads this as an artifact.
    """
    modules = manifest["modules"]
    models = [m for mod in modules for m in mod["models"]]
    mapping = manifest["frontend_backend_mapping"]
    stats = {
        "backend_modules": len(modules),
        "modules_with_manifests": sum(1 for mod in modules if mod["manifest"]),
        "total_models": len(models),
        "total_columns": sum(len(m["columns"]) for m in models),
        "total_relationships": sum(len(m["relationships"]) for m in models),
        "total_routes": sum(len(mod["routes"]) for mod in modules),
        "total_schemas": sum(len(mod["schemas"]) for mod in modules),
        "total_python_files": sum(len(mod["files"]) for mod in modules),
        "frontend_features": len(manifest["frontend_features"]),
        "frontend_backend_mapped": sum(1 for v in mapping.values() if v is not None),
    }
    stats.update(scan_frontend_counts(root / "frontend" / "src" / "features"))
    return stats


def render_manifest(manifest: dict[str, Any]) -> str:
    """Serialise a manifest to the exact text the committed file carries.

    Kept as a function rather than inlined at the one call site below, because
    it is no longer the one call site: scripts/check_architecture_manifest.py
    renders the tree and compares the result against the committed file, and
    that comparison is only meaningful if both sides are serialised by the same
    code. Two hand-maintained copies of these arguments would agree until one of
    them changed, and then the guard would report drift that is nothing but its
    own formatting.

    Returns LF line endings regardless of platform, because the string is built
    here rather than written through a text stream. The write below does pass it
    through one, so the FILE gets CRLF on Windows; see the note there.
    """
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate architecture manifest for OpenConstructionERP.")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
        help="Repository root directory (default: current directory)",
    )
    parser.add_argument(
        "--stats-out",
        type=Path,
        help="Also write the volatile counters (not part of the committed manifest) to this JSON file",
    )
    args = parser.parse_args()
    root = args.root.resolve()

    print(f"Repository root: {root}")

    manifest = generate_manifest(root)

    # Write output
    output_dir = root / "frontend" / "src" / "features" / "architecture"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "architecture_manifest.json"

    # No newline= argument, so on Windows this writes CRLF while the same run on
    # Linux writes LF. That is survivable rather than tidy: .gitattributes has no
    # rule for *.json and this repository's Windows clones run with
    # core.autocrlf=true, which normalises the blob back to LF on commit, so the
    # committed artifact is LF whoever generated it. The guard does not depend on
    # that holding - it reads the committed file with universal newlines, so a
    # clone configured the other way is compared correctly too.
    output_path.write_text(
        render_manifest(manifest),
        encoding="utf-8",
    )

    print(f"\nOutput written to: {output_path}")

    stats = volatile_stats(manifest, root)
    if args.stats_out:
        args.stats_out.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print("\n" + "=" * 60)
    print("  ARCHITECTURE MANIFEST - SUMMARY (counters are not committed)")
    print("=" * 60)
    for key, value in stats.items():
        print(f"  {key:<26} {value}")
    print("=" * 60)


if __name__ == "__main__":
    main()
