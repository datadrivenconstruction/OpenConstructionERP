# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Public results page for the quantities-to-cost benchmark: one Markdown and one HTML file per release."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

_LANES = {
    "ifc": "IFC model -> quantities -> cost",
    "pdf": "PDF drawing -> quantities -> cost",
}
_REPRO = (
    "cd backend\n"
    "python -m tests.takeoff_eval cost --split {split} --label {label} --report ../docs/benchmarks/qto-cost/results"
)


def _pct(v: Any) -> str:
    return "-" if v is None else f"{v:.2f} %"


def _share(v: Any) -> str:
    return "-" if v is None else f"{100 * v:.1f} %"


def _rows(result: dict[str, Any], lane: str) -> list[list[str]]:
    data = result[lane]
    out = []
    for name, s in [("all", data["all"]), *data["by_preset"].items()]:
        out.append(
            [
                name,
                str(s["scenes"]),
                str(s["positions"]),
                _share(s["coverage"]),
                _pct(s["qty_err_pct"]["median"]),
                _pct(s["qty_err_pct"]["mean"]),
                _pct(s["cost_err_pct"]["mean"]),
                _pct(s["total_cost_err_pct_mean"]),
                _share(s["no_source_share"]),
                _share(s["deterministic_rate"]),
            ]
        )
    return out


HEAD = [
    "preset",
    "scenes",
    "positions",
    "coverage",
    "qty error median",
    "qty error mean",
    "cost error mean",
    "total cost error",
    "lines without source",
    "deterministic",
]


def _pos_rows(result: dict[str, Any], lane: str) -> list[list[str]]:
    return [[k, _pct(v)] for k, v in result[lane]["all"]["qty_err_pct_by_position"].items()]


def markdown(result: dict[str, Any], label: str, git: str = "") -> str:
    lines = [
        f"# Quantities to cost benchmark: {label}",
        "",
        f"Engine `{result['engine']}`, split `{result['split']}`, commit `{git or '-'}`, run time {result['seconds']} s.",
        "Truth comes from the generator's geometry; all inputs are generated (CC0-1.0) and the rates are fictional.",
        "",
    ]
    for lane, title in _LANES.items():
        if lane not in result:
            continue
        lines += [f"## {title}", "", f"Mappings: `{result[lane]['mappings']}`.", ""]
        lines.append("| " + " | ".join(HEAD) + " |")
        lines.append("|" + "---|" * len(HEAD))
        lines += ["| " + " | ".join(r) + " |" for r in _rows(result, lane)]
        lines += ["", "Mean quantity error by position:", "", "| position | qty error mean |", "|---|---|"]
        lines += [f"| {a} | {b} |" for a, b in _pos_rows(result, lane)]
        lines.append("")
    lines += ["## Reproduce", "", "```", _REPRO.format(split=result["split"], label=label), "```", ""]
    return "\n".join(lines)


def _table(head: list[str], rows: list[list[str]]) -> str:
    th = "".join(f"<th>{html.escape(h)}</th>" for h in head)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>"


def html_page(result: dict[str, Any], label: str, git: str = "") -> str:
    parts = [
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        f"<title>Quantities to cost benchmark {html.escape(label)}</title>",
        "<style>body{font:15px/1.5 system-ui,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;"
        "color:#1d1d1f;background:#fff}h1{font-size:1.6rem}h2{font-size:1.2rem;margin-top:2rem}"
        "table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;margin:.5rem 0 1rem}"
        "th,td{border-bottom:1px solid #e5e5ea;padding:.4rem .6rem;text-align:right}"
        "th:first-child,td:first-child{text-align:left}th{font-weight:600;color:#6e6e73}"
        "pre{background:#f5f5f7;padding:1rem;overflow:auto;border-radius:8px}"
        "@media (prefers-color-scheme:dark){body{background:#111;color:#f5f5f7}th,td{border-color:#333}"
        "pre{background:#1c1c1e}}</style></head><body>",
        f"<h1>Quantities to cost benchmark: {html.escape(label)}</h1>",
        f"<p>Engine <code>{html.escape(result['engine'])}</code>, split <code>{html.escape(result['split'])}</code>, "
        f"commit <code>{html.escape(git or '-')}</code>. Truth comes from the generator's geometry; all inputs are "
        "generated (CC0-1.0) and the rates are fictional.</p>",
    ]
    for lane, title in _LANES.items():
        if lane not in result:
            continue
        parts.append(f"<h2>{html.escape(title)}</h2>")
        parts.append(_table(HEAD, _rows(result, lane)))
        parts.append(_table(["position", "qty error mean"], _pos_rows(result, lane)))
    parts.append("<h2>Reproduce</h2><pre>" + html.escape(_REPRO.format(split=result["split"], label=label)) + "</pre>")
    parts.append("</body></html>")
    return "\n".join(parts)


def write(result: dict[str, Any], label: str, directory: Path, git: str = "") -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    md = directory / f"{label}.md"
    page = directory / f"{label}.html"
    md.write_text(markdown(result, label, git), encoding="utf-8")
    page.write_text(html_page(result, label, git), encoding="utf-8")
    return [md, page]
