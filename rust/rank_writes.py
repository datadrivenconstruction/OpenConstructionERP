"""Rank the write routes of the Python modules by how much each one does.

    python rust/rank_writes.py --out writes_ranked.jsonl

It reads the source and runs nothing. From every handler it follows the calls into its own module and
notes what a port has to reproduce: tables, events and their subscribers, history rows, files, other
modules, rules, background work. One line per route, the simplest first, with the reasons. A name
that several functions carry counts for all of them, so a route is rather called too hard than too
simple. Every path also exists with underscores instead of hyphens; that alias is not a route of its own.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent / "backend" / "app"
WRITES = {"post", "put", "patch", "delete"}

#: What a word in the code means: weight, reason. Matched against the names a function uses.
SIGNS: list[tuple[str, int, str]] = [
    (
        r"UploadFile|StreamingResponse|FileResponse|save_upload|get_storage|storage_backend|open|write_bytes",
        100,
        "files",
    ),
    (r"httpx|aiohttp|smtplib|send_email|EmailService", 100, "external service"),
    (r"\w*(llm|LLM|anthropic|openai|embedding|Embedding)\w*", 100, "model or vectors"),
    (
        r"create_task|BackgroundTasks|add_task|run_in_executor|to_thread|job_runner|submit_job|Celery\w*",
        60,
        "background work",
    ),
    (r"reportlab|openpyxl|render_pdf|build_pdf|Workbook|ElementTree|etree", 100, "documents"),
    (r"validation_engine|ValidationEngine|run_validation|rule_registry", 50, "rule engine"),
    (r"async_session_factory|begin_nested|independent_session", 40, "a transaction of its own"),
    (r"rate_limit\w*|\w*_limiter|RateLimiter", 30, "request limit"),
    (r"fx_rates|convert_currency|to_base_currency|fx_\w+", 30, "currencies"),
    (r"optimistic_lock|if_match|expected_version|check_version", 15, "version check"),
    (r"with_for_update|pg_advisory\w*|advisory_lock", 15, "row lock"),
    (r"idempotency\w*", 30, "idempotency key"),
    (r"\w*[Ff]sm\w*|transition\w*|workflow_engine", 20, "state machine"),
    (r"log_activity|record_audit|audit_log|log_audit", 6, "history row"),
    (r"create_notification|notify_\w+|NotificationService", 30, "notifications"),
    (r"hash_password|verify_password|create_access_token|encrypt\w*|decrypt\w*|sign_url", 60, "secrets"),
    (r"cache\w*|\w*_cache|invalidate\w*", 25, "cache of the process"),
    (r"t|translate", 3, "translated text"),
    (r"sanitize\w*|strip_html|clean_html", 5, "text cleaning"),
    (r"next_code|next_number|sequence_code\w*|_next_\w+", 15, "numbering"),
    (r"flag_modified|metadata_", 4, "stored JSON"),
]
PUBLISH = {"publish", "publish_detached", "publish_after_commit", "_safe_publish", "safe_publish"}
#: Names every module has; following them would join unrelated code.
COMMON = {
    "get",
    "add",
    "all",
    "first",
    "list",
    "dict",
    "set",
    "append",
    "update",
    "items",
    "values",
    "execute",
    "count",
}


@dataclass
class Function:
    module: str
    file: Path
    node: ast.FunctionDef | ast.AsyncFunctionDef
    owner: str | None
    names: set[str] = field(default_factory=set)
    #: The name called and what it is called on.
    calls: set[tuple[str, str]] = field(default_factory=set)
    events: set[str] = field(default_factory=set)
    foreign: set[str] = field(default_factory=set)


@dataclass
class Source:
    functions: dict[str, list[Function]] = field(default_factory=lambda: defaultdict(list))
    tables: dict[str, str] = field(default_factory=dict)
    texts: dict[str, str] = field(default_factory=dict)
    #: Names imported from other modules.
    foreign: dict[str, str] = field(default_factory=dict)
    #: The prefix of a router, by file and name.
    routers: dict[tuple[Path, str], str] = field(default_factory=dict)
    #: The same for a file whose router is included with a prefix, by the last part of its name.
    included: dict[str, str] = field(default_factory=dict)


def text_of(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def imported(tree: ast.Module, router: ast.expr) -> list[str]:
    """The file a router that is included comes from."""
    name = router.value if isinstance(router, ast.Attribute) else router
    name = name.id if isinstance(name, ast.Name) else ""
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if (alias.asname or alias.name) == name:
                    return [alias.name if isinstance(router, ast.Attribute) else (node.module or "").split(".")[-1]]
    return []


def called(node: ast.Call) -> str:
    return node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")


def read(function: Function, source: Source) -> None:
    for node in ast.walk(function.node):
        if isinstance(node, ast.Name):
            function.names.add(node.id)
        elif isinstance(node, ast.Attribute):
            function.names.add(node.attr)
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("app.modules."):
            other = (node.module or "").split(".")[2]
            if other != function.module:
                function.foreign.add(other)
        if isinstance(node, ast.Call):
            on = node.func.value if isinstance(node.func, ast.Attribute) else None
            holder = on.func if isinstance(on, ast.Call) else on
            function.calls.add((called(node), getattr(holder, "attr", getattr(holder, "id", ""))))
            if called(node) in PUBLISH:
                values = [*node.args, *(word.value for word in node.keywords)]
                found = [text_of(value) or source.texts.get(getattr(value, "id", ""), "") for value in values]
                function.events.add(next((text for text in found if "." in text), "?"))
    function.foreign |= {source.foreign[name] for name in function.names if name in source.foreign}


def functions(tree: ast.Module) -> Iterator[tuple[ast.FunctionDef | ast.AsyncFunctionDef, str | None]]:
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            yield node, None
        elif isinstance(node, ast.ClassDef):
            for part in node.body:
                if isinstance(part, ast.FunctionDef | ast.AsyncFunctionDef):
                    yield part, node.name


def load(module: str, folder: Path) -> Source:
    source = Source()
    trees = []
    for file in sorted(folder.rglob("*.py")):
        tree = ast.parse(file.read_text(encoding="utf-8"))
        trees.append((file, tree))
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("app.modules."):
                other = (node.module or "").split(".")[2]
                if other != module:
                    source.foreign |= {alias.asname or alias.name: other for alias in node.names}
            elif isinstance(node, ast.ClassDef):
                for part in node.body:
                    if isinstance(part, ast.Assign) and getattr(part.targets[0], "id", "") == "__tablename__":
                        source.tables[node.name] = text_of(part.value) or "?"
            elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
                if (value := text_of(node.value)) is not None:
                    source.texts[name] = value
                elif isinstance(node.value, ast.Call) and called(node.value) == "APIRouter":
                    prefix = next((text_of(word.value) for word in node.value.keywords if word.arg == "prefix"), "")
                    source.routers[file, name] = prefix or ""
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and called(node) == "include_router" and node.args:
                prefix = next((text_of(word.value) for word in node.keywords if word.arg == "prefix"), "")
                for name in imported(tree, node.args[0]) if prefix else []:
                    source.included[name] = prefix or ""
    for file, tree in trees:
        for node, owner in functions(tree):
            function = Function(module, file, node, owner)
            read(function, source)
            source.functions[node.name].append(function)
    return source


def subscribed() -> set[str]:
    """Events a module listens to by name. The webhooks listen to every event and are not counted."""
    found: set[str] = set()
    for file in APP.rglob("*.py"):
        text = file.read_text(encoding="utf-8")
        if "subscribe(" not in text and ".on(" not in text:
            continue
        names = re.findall(r"""["']([a-z_]+(?:\.[a-z_]+)+)["']""", text)
        direct = re.findall(r"""(?:subscribe|subscribe_once|\.on)\(\s*["']([\w.]+)["']""", text)
        # A loop over a table of names subscribes to all names of the file.
        found |= set(names if re.search(r"subscribe\w*\(\s*\w+\s*,", text) else direct)
    return found


def reach(start: Function, source: Source) -> list[Function]:
    """The function and all it may call in its own module."""
    seen, todo = {id(start): start}, [start]
    while todo:
        caller = todo.pop()
        for name, holder in caller.calls:
            if name in COMMON and not re.search(r"svc|service|repo", holder, re.IGNORECASE):
                continue
            found = source.functions.get(name, [])
            if holder in ("self", "cls"):
                found = [other for other in found if other.owner == caller.owner] or found
            for other in found:
                # A handler is never called by another one through a service of the same name.
                if id(other) not in seen and not routes_of(other.node):
                    seen[id(other)] = other
                    todo.append(other)
    return list(seen.values())


def routes_of(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[tuple[str, str, str]]:
    """Router name, method and path of every write a function answers."""
    found = []
    for mark in node.decorator_list:
        if isinstance(mark, ast.Call) and isinstance(mark.func, ast.Attribute) and mark.func.attr in WRITES:
            path = (
                text_of(mark.args[0])
                if mark.args
                else text_of(next((w.value for w in mark.keywords if w.arg == "path"), None))
            )
            if path is not None:
                found.append((getattr(mark.func.value, "id", ""), mark.func.attr, path))
    return found


def judge(start: Function, method: str, source: Source, listened: set[str]) -> dict[str, object]:
    reached = reach(start, source)
    names = set().union(*(function.names for function in reached))
    events = set().union(*(function.events for function in reached))
    foreign = set().union(*(function.foreign for function in reached))
    tables = {source.tables[name] for name in names if name in source.tables}
    lines = sum((function.node.end_lineno or 0) - function.node.lineno for function in reached)
    score, reasons = 0, []
    for pattern, weight, reason in SIGNS:
        if hits := sorted(name for name in names if re.fullmatch(pattern, name)):
            score += weight
            reasons.append(f"{reason} ({', '.join(hits[:3])})")
    if events:
        heard = sorted(events & listened)
        score += 10 * len(events) + 10 * len(heard) + (20 if "?" in events else 0)
        reasons.append(f"events {', '.join(sorted(events))}" + (f", heard by {', '.join(heard)}" if heard else ""))
    if foreign:
        score += 20 * len(foreign)
        reasons.append(f"other modules: {', '.join(sorted(foreign))}")
    if not tables:
        score += 30
        reasons.append("no table found, read the code")
    if len(tables) > 1:
        score += 8 * (len(tables) - 1)
        reasons.append(f"{len(tables)} tables")
    score += lines // 10
    reasons.append(f"{lines} lines in {len(reached)} functions")
    marks = "simple" if score <= 40 else "medium" if score <= 110 else "hard"
    return {"score": score, "class": marks, "reasons": reasons, "tables": sorted(tables), "events": sorted(events)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    listened = subscribed()
    ported = {path.parent.parent.name for path in (HERE / "modules").glob("*/src/lib.rs")}
    rows = []
    for folder in sorted(path for path in (APP / "modules").iterdir() if (path / "manifest.py").is_file()):
        source = load(folder.name, folder)
        for listed in source.functions.values():
            for function in listed:
                for router, method, path in routes_of(function.node):
                    prefix = source.included.get(function.file.stem, "") + source.routers.get(
                        (function.file, router), ""
                    )
                    full = f"/api/v1/{folder.name.replace('_', '-')}{prefix}{path}"
                    about = judge(function, method, source, listened)
                    rows.append(
                        {
                            "module": folder.name,
                            "handler": function.node.name,
                            "method": method.upper(),
                            "path": full,
                            "at": f"{function.file.relative_to(APP.parent).as_posix()}:{function.node.lineno}",
                            "reads_ported": folder.name in ported,
                            **about,
                        }
                    )
    rows.sort(key=lambda row: (row["score"], row["module"], row["path"], row["method"]))
    with args.out.open("w", encoding="utf-8", newline="\n") as out:
        for rank, row in enumerate(rows, 1):
            out.write(json.dumps({"rank": rank, **row}, ensure_ascii=False) + "\n")
    print(f"{len(rows)} write routes: {dict(Counter(row['class'] for row in rows))}")


if __name__ == "__main__":
    main()
