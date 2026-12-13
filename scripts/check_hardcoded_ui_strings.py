#!/usr/bin/env python3
"""Hardcoded user-visible English ratchet (JSX text, toast calls, option tables).

The key gates only ask whether a KEY is answered by the locale files. A string
that never became a key is never asked about, so it renders in English in every
language. check_a11y_attribute_ratchet.py covers aria-label/title/alt/placeholder
attributes; this gate covers the three other places prose hides:

  1. jsx_text   - prose written between tags: <p>Loading elements...</p>
  2. toast      - toast.success('Saved') / addToast({ title: 'Saved' }) with a literal
  3. data_label - label/title/description/name/hint/message: 'Prose' in tables that
                  a component later renders (option lists, presets, group names)

Strings wrapped by t(...) or a *.defaultValue are never findings: they have a key.
Existing debt is recorded in scripts/hardcoded_ui_strings_baseline.json keyed by
(file, kind, text) with a count, never by line number. A new finding fails; a
baseline entry that no longer exists also fails, so the file keeps telling the
truth (regenerate with --update-baseline after fixing).

    python scripts/check_hardcoded_ui_strings.py
    python scripts/check_hardcoded_ui_strings.py --update-baseline
    python scripts/check_hardcoded_ui_strings.py --list [path-substring]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_a11y_attribute_ratchet import (  # noqa: E402
    REPO_ROOT,
    is_human_prose,
    rel_of,
    walk_files,
)

BASELINE_PATH = os.path.join(REPO_ROOT, "scripts", "hardcoded_ui_strings_baseline.json")

# Prose has at least two words, or one capitalised word of 4+ letters.
_WORDISH = re.compile(r"[A-Za-z][A-Za-z'’\-]*")


def _is_prose(value: str) -> bool:
    v = value.strip()
    if not is_human_prose(v):
        return False
    words = _WORDISH.findall(v)
    if len(words) >= 2:
        return True
    return len(words) == 1 and len(words[0]) >= 4 and words[0][0].isupper()


def _strip_comments(text: str) -> str:
    """Blank comments but keep offsets/newlines so line numbers stay valid."""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "\"'`":
            q = c
            j = i + 1
            while j < n and text[j] != q:
                if text[j] == "\\":
                    j += 1
                elif q != "`" and text[j] == "\n":
                    break
                j += 1
            out.append(text[i : j + 1])
            i = j + 1
        elif c == "/" and i + 1 < n and text[i + 1] == "/" and (i == 0 or text[i - 1] != ":"):
            j = text.find("\n", i)
            j = n if j == -1 else j
            out.append(" " * (j - i))
            i = j
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            j = n if j == -1 else j + 2
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


# >text< on one line, or a whole line of bare text between JSX tags.
_JSX_INLINE = re.compile(r">([^<>{}=;]*[A-Za-z][^<>{}=;]*)<")
_JSX_LINE = re.compile(r"^\s*([A-Z][^<>{}=;()\[\]`\"]*[A-Za-z.!?:…])\s*$")
_TAG_BEFORE = re.compile(r"<[A-Za-z][\w.]*(?:\s[^<]*)?>$")
_CODEISH_LINE = re.compile(r"^(?:return|import|export|const|let|var|if|else|case|default|type|interface|function)\b")


def find_jsx_text(text: str):
    out = []
    lines = text.split("\n")
    for idx, line in enumerate(lines):
        for m in _JSX_INLINE.finditer(line):
            seg = m.group(1).strip()
            # A comparison or a generic such as Promise<void> is not JSX text:
            # the tag's '<' must not hug an identifier.
            if re.search(r"[|&?]|=>|\bas\b\s*[A-Z]|^[,;]", seg) or not _is_prose(seg):
                continue
            tag = _TAG_BEFORE.search(line[: m.start() + 1])
            if tag and not (tag.start() > 0 and re.match(r"\w", line[tag.start() - 1])):
                out.append(seg)
        m = _JSX_LINE.match(line)
        if m and not _CODEISH_LINE.match(line.strip()):
            prev = lines[idx - 1].rstrip() if idx else ""
            nxt = lines[idx + 1].lstrip() if idx + 1 < len(lines) else ""
            # only when sandwiched in JSX: previous line ends a tag, next starts a tag/expr
            if prev.endswith(">") and (nxt.startswith("<") or nxt.startswith("{")) and _is_prose(m.group(1)):
                out.append(m.group(1).strip())
    return out


_TOAST_FN = (
    r"(?:toast(?:\.(?:success|error|info|warning|warn|message|loading))?|(?:add|show|push)Toast|notify|showToast)"
)
_TOAST_STR = re.compile(
    _TOAST_FN + r"\s*\(\s*(?:\{[^{}]*?\b(?:title|message|description|text)\s*:\s*)?(['\"])((?:\\.|(?!\1)[^\\\n])*)\1"
)
_TOAST_OBJ = re.compile(r"\b(?:title|message|description)\s*:\s*(['\"])((?:\\.|(?!\1)[^\\\n])*)\1")


def find_toasts(text: str):
    out = []
    for m in _TOAST_STR.finditer(text):
        if _is_prose(m.group(2)):
            out.append(m.group(2))
    return out


_TOAST_TPL = re.compile(r"(?<![\w.])(?:title|message|description)\s*:\s*`([^`\n]*)`")


def find_template_toasts(text: str):
    """Prose inside a template literal handed to a toast: `${n} items imported`."""
    if "oast" not in text:
        return []
    out = []
    for m in _TOAST_TPL.finditer(text):
        shown = re.sub(r"\$\{[^}]*\}", "{}", m.group(1)).strip()
        if len(re.findall(r"[A-Za-z]{3,}", shown)) >= 2 and _is_prose(shown.replace("{}", "").strip() or shown):
            out.append(shown)
    return out


_DATA_KEYS = ("label", "title", "description", "hint", "name_en", "caption", "tooltip", "subtitle", "heading")
_DATA_LIT = re.compile(r"(?<![\w.])(" + "|".join(_DATA_KEYS) + r")\s*:\s*(['\"])((?:\\.|(?!\2)[^\\\n])*)\2")


def find_data_labels(text: str):
    out = []
    for m in _DATA_LIT.finditer(text):
        val = m.group(3)
        # Only prose with a capital or a space: option text, not css/id tokens.
        if _is_prose(val) and (" " in val or val[0].isupper()):
            out.append(val)
    return out


def _detectors(rel: str):
    """Content catalogues under data/ are translated by their own pipeline."""
    ds = [("jsx_text", find_jsx_text), ("toast", find_toasts), ("toast", find_template_toasts)]
    if rel.endswith(".tsx") and "/data/" not in rel:
        ds.append(("data_label", find_data_labels))
    return ds


def scan_file(path: str):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
    except OSError:
        return []
    text = _strip_comments(raw)
    findings = []
    rel = rel_of(path)
    for kind, fn in _detectors(rel):
        for s in fn(text):
            findings.append((rel, kind, s.strip()))
    return findings


def scan_text(rel: str, text: str):
    """Test seam: scan source held in memory."""
    t = _strip_comments(text)
    out = []
    for kind, fn in _detectors(rel):
        out += [(rel, kind, s.strip()) for s in fn(t)]
    return out


BACKEND_APP = os.path.join(REPO_ROOT, "backend", "app")
# detail="Sentence ..." handed to an HTTP error: shown to the user as written.
_BACKEND_DETAIL = re.compile(r"""detail\s*=\s*f?(['"])[A-Z][a-z]+ [a-z]""")


def scan_backend() -> dict:
    """Per-file counts of English sentences used as HTTP error details.

    Counts only (the sentences are 2.5k): a file may not gain literals, and the
    translated path is app.core.i18n (translate / locale-aware detail).
    """
    out: dict = {}
    for root, dirs, names in os.walk(BACKEND_APP):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", "tests")]
        for n in names:
            if not n.endswith(".py") or n.startswith("test_"):
                continue
            p = os.path.join(root, n)
            try:
                text = Path(p).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            c = len(_BACKEND_DETAIL.findall(text))
            if c:
                out[os.path.relpath(p, BACKEND_APP).replace("\\", "/")] = c
    return out


def scan_tree() -> Counter:
    c: Counter = Counter()
    for p in walk_files():
        for f in scan_file(p):
            c[f] += 1
    return c


def _key(f) -> str:
    return "\t".join(f)


def load_baseline() -> Counter:
    if not os.path.exists(BASELINE_PATH):
        return Counter()
    with open(BASELINE_PATH, encoding="utf-8") as fh:
        data = json.load(fh)
    out: Counter = Counter()
    for file, kinds in data["files"].items():
        for kind, texts in kinds.items():
            for s, n in texts.items():
                out[(file, kind, s)] = n
    return out


def write_baseline(c: Counter) -> None:
    files: dict = {}
    for (file, kind, s), n in sorted(c.items()):
        files.setdefault(file, {}).setdefault(kind, {})[s] = n
    payload = {
        "_doc": "Declared debt for scripts/check_hardcoded_ui_strings.py. May only shrink.",
        "total": sum(c.values()),
        "files": files,
        "backend_detail_literals": scan_backend(),
    }
    with open(BASELINE_PATH, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")


def diff(current: Counter, base: Counter):
    new = [(k, n - base.get(k, 0)) for k, n in current.items() if n > base.get(k, 0)]
    stale = [(k, n - current.get(k, 0)) for k, n in base.items() if n > current.get(k, 0)]
    return sorted(new), sorted(stale)


_DEFECTIVE = {
    "jsx_text": 'export const A = () => (\n  <p className="x">Vector search not available</p>\n);\n',
    "toast": "addToast({ type: 'error', title: `Failed to load ${name} vectors` });\n",
    "data_label": "const O = [{ value: 'a', label: 'Latin America (Other)' }];\n",
}
_CLEAN = (
    "export const A = () => (\n  <p>{t('a.b', { defaultValue: 'Vector search not available' })}</p>\n);\n",
    "addToast({ type: 'error', title: t('a.c', { defaultValue: 'Failed' }) });\n",
    "const x: Promise<void> = f(a > 1 ? 'Open' : 'Closed');\nconst m = new Map<string, Promise<Foo>>();\n",
    "// <p>Commented out text</p>\nconst k = 1; const o = { id: 'x', label: 'm2' };\n",
)


def selftest() -> int:
    """Each detector must see its own defect and stay quiet on clean code."""
    bad = 0
    for kind, src in _DEFECTIVE.items():
        found = [f for f in scan_text("features/x/Selftest.tsx", src) if f[1] == kind]
        if not found:
            print(f"selftest: detector {kind!r} did not fire on its defect")
            bad += 1
    for src in _CLEAN:
        found = scan_text("features/x/Selftest.tsx", src)
        if found:
            print(f"selftest: false positive on clean source: {found}")
            bad += 1
    print("selftest ok" if not bad else f"selftest FAILED ({bad})")
    return 1 if bad else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--list", nargs="?", const="", default=None)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    cur = scan_tree()
    if a.list is not None:
        for (f, k, s), n in sorted(cur.items()):
            if a.list in f:
                print(f"{f}\t{k}\t{n}\t{s}")
        print(f"total {sum(cur.values())}", file=sys.stderr)
        return 0
    if a.update_baseline:
        write_baseline(cur)
        print(f"baseline written: {sum(cur.values())} findings in {len({k[0] for k in cur})} files")
        return 0
    new, stale = diff(cur, load_baseline())
    base_be = {}
    if os.path.exists(BASELINE_PATH):
        with open(BASELINE_PATH, encoding="utf-8") as fh:
            base_be = json.load(fh).get("backend_detail_literals", {})
    cur_be = scan_backend()
    grew = {f: (base_be.get(f, 0), n) for f, n in cur_be.items() if n > base_be.get(f, 0)}
    if grew:
        print("NEW English HTTP error details in backend (use app.core.i18n):")
        for f, (was, now) in sorted(grew.items()):
            print(f"  backend/app/{f}: {was} -> {now}")
        new = new or [None]
    if new:
        print(
            "NEW hardcoded user-visible strings (wrap in t('key', { defaultValue })"
            " and add the key with scripts/i18n.py):"
        )
        for (f, k, s), n in new:
            print(f"  {f} [{k}] {s!r}" + (f" x{n}" if n > 1 else ""))
    if stale:
        print("Baseline entries that no longer exist (run --update-baseline):")
        for (f, k, s), n in stale[:50]:
            print(f"  {f} [{k}] {s!r}")
        if len(stale) > 50:
            print(f"  ... and {len(stale) - 50} more")
    if new or stale:
        return 1
    print(f"ok: {sum(cur.values())} declared findings, no new ones")
    return 0


if __name__ == "__main__":
    sys.exit(main())
