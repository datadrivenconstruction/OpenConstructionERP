#!/usr/bin/env python3
"""Complete a CycloneDX 1.6 SBOM for a release and optionally derive SPDX 2.3.

The generators (cyclonedx-py, @cyclonedx/cyclonedx-npm, cargo-cyclonedx) describe the
components. This script adds what a Cyber Resilience Act file also needs and only
states what is already known:

* product name, version, manufacturer and contact in ``metadata``;
* hashes lifted from ``externalReferences`` or from a ``pip install --report``;
* a component supplier only where the component itself names a publisher or author;
* a timestamp and serial number derived from the release, so that the same release
  regenerates the same bytes.

Nothing is invented: gaps are counted and printed, never filled with a guess.
Standard library only, so it runs on a bare CI runner.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

MANUFACTURER_NAME = "DataDrivenConstruction"
MANUFACTURER_URL = "https://datadrivenconstruction.io"
CONTACT_EMAIL = "info@datadrivenconstruction.io"
PRODUCT_URL = "https://openconstructionerp.com"
REPO_URL = "https://github.com/datadrivenconstruction/OpenConstructionERP"
PRODUCT_LICENSE = "AGPL-3.0-or-later"

PRODUCTS = {
    "backend": ("OpenConstructionERP backend (Python wheel)", "pypi"),
    "frontend": ("OpenConstructionERP web frontend (production dependencies)", "npm"),
    "desktop": ("OpenConstructionERP desktop shell (Tauri)", "cargo"),
}


def _org() -> dict:
    return {
        "name": MANUFACTURER_NAME,
        "url": [MANUFACTURER_URL],
        "contact": [{"name": MANUFACTURER_NAME, "email": CONTACT_EMAIL}],
    }


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _pip_hashes(report_path: str) -> dict[tuple[str, str], str]:
    """Map (normalised name, version) to the sha256 of the archive pip installed."""
    out: dict[tuple[str, str], str] = {}
    data = json.loads(Path(report_path).read_text(encoding="utf-8"))
    for item in data.get("install", []):
        meta = item.get("metadata", {})
        archive = item.get("download_info", {}).get("archive_info", {})
        sha = archive.get("hashes", {}).get("sha256")
        if not sha and str(archive.get("hash", "")).startswith("sha256="):
            sha = archive["hash"].split("=", 1)[1]
        if sha and meta.get("name") and meta.get("version"):
            out[(_norm(meta["name"]), meta["version"])] = sha
    return out


def _walk(components: list[dict]):
    for comp in components:
        yield comp
        yield from _walk(comp.get("components", []))


def fold_installed_root(doc: dict) -> int:
    """Drop what an environment scan lists beyond the product's own dependency tree.

    An environment contains the product itself, plus installer tooling that is not
    part of what ships. The product's own entry is folded into the root component and
    only what it depends on, directly or not, is kept. Returns the number dropped.
    """
    root = doc["metadata"]["component"]
    own = next((c for c in doc.get("components", []) if _norm(c.get("name", "")) == _norm(root["name"])), None)
    if own is None:
        return 0
    graph = {d["ref"]: d.get("dependsOn", []) for d in doc.get("dependencies", [])}
    keep, todo = set(), list(graph.get(own["bom-ref"], []))
    while todo:
        ref = todo.pop()
        if ref not in keep:
            keep.add(ref)
            todo.extend(graph.get(ref, []))
    before = len(doc["components"])
    doc["components"] = [c for c in doc["components"] if c.get("bom-ref") in keep]
    root_ref = root.setdefault("bom-ref", own["bom-ref"])
    doc["dependencies"] = [{"ref": root_ref, "dependsOn": sorted(graph.get(own["bom-ref"], []))}] + [
        d for d in doc.get("dependencies", []) if d["ref"] in keep
    ]
    return before - len(doc["components"])


def enrich(doc: dict, kind: str, version: str, pip_report: str | None, stamp: str | None) -> dict:
    title, _eco = PRODUCTS[kind]
    meta = doc.setdefault("metadata", {})
    meta["manufacturer"] = _org()
    meta["supplier"] = _org()
    meta["lifecycles"] = [{"phase": "build"}]
    if stamp:
        meta["timestamp"] = stamp
    props = [p for p in meta.get("properties", []) if p.get("name") not in {"ddc:product", "ddc:sbom-scope"}]
    props += [{"name": "ddc:product", "value": "OpenConstructionERP"}, {"name": "ddc:sbom-scope", "value": kind}]
    meta["properties"] = props

    root = meta.setdefault("component", {"type": "application", "name": f"openconstructionerp-{kind}"})
    root["type"] = "application"
    root["version"] = version
    root["description"] = title
    root["supplier"] = _org()
    root["manufacturer"] = _org()
    root["licenses"] = [{"license": {"id": PRODUCT_LICENSE}}]
    refs = {r.get("type"): r for r in root.get("externalReferences", [])}
    refs.setdefault("website", {"type": "website", "url": PRODUCT_URL})
    refs.setdefault("vcs", {"type": "vcs", "url": REPO_URL})
    refs.setdefault("issue-tracker", {"type": "issue-tracker", "url": f"{REPO_URL}/issues"})
    refs["security-contact"] = {"type": "security-contact", "url": f"mailto:{CONTACT_EMAIL}"}
    root["externalReferences"] = list(refs.values())

    if kind == "backend":
        fold_installed_root(doc)

    hashes = _pip_hashes(pip_report) if pip_report else {}
    for comp in _walk(doc.get("components", [])):
        if not comp.get("hashes"):
            lifted = [h for r in comp.get("externalReferences", []) for h in r.get("hashes", [])]
            sha = hashes.get((_norm(comp.get("name", "")), comp.get("version", "")))
            if sha:
                lifted = [{"alg": "SHA-256", "content": sha}]
            if lifted:
                comp["hashes"] = lifted
        if not comp.get("supplier"):
            who = comp.get("publisher") or comp.get("author")
            if who:
                comp["supplier"] = {"name": str(who).split("<")[0].strip()}

    doc["serialNumber"] = "urn:uuid:{}".format(uuid.uuid5(uuid.NAMESPACE_URL, f"{REPO_URL}/releases/{version}#{kind}"))
    return doc


def coverage(doc: dict) -> dict:
    comps = list(_walk(doc.get("components", [])))
    n = len(comps)

    def have(pred) -> int:
        return sum(1 for c in comps if pred(c))

    return {
        "components": n,
        "purl": have(lambda c: c.get("purl")),
        "version": have(lambda c: c.get("version")),
        "licenses": have(lambda c: c.get("licenses")),
        "hashes": have(lambda c: c.get("hashes")),
        "supplier": have(lambda c: c.get("supplier")),
    }


def _spdx_license(comp: dict) -> str:
    ids = []
    for entry in comp.get("licenses", []):
        if entry.get("expression"):
            return entry["expression"]
        lic = entry.get("license", {})
        if lic.get("id"):
            ids.append(lic["id"])
        else:
            return "NOASSERTION"
    return " AND ".join(ids) if ids else "NOASSERTION"


_ALG = {"SHA-1": "SHA1", "SHA-256": "SHA256", "SHA-384": "SHA384", "SHA-512": "SHA512", "MD5": "MD5"}


def to_spdx(doc: dict) -> dict:
    meta = doc["metadata"]
    root = meta["component"]
    ids: dict[str, str] = {}
    packages = []

    def package(comp: dict, spdx_id: str) -> dict:
        supplier = comp.get("supplier", {}).get("name")
        pkg = {
            "SPDXID": spdx_id,
            "name": comp["name"] if not comp.get("group") else f"{comp['group']}/{comp['name']}",
            "versionInfo": comp.get("version", ""),
            "downloadLocation": "NOASSERTION",
            "filesAnalyzed": False,
            "supplier": f"Organization: {supplier}" if supplier else "NOASSERTION",
            "licenseConcluded": "NOASSERTION",
            "licenseDeclared": _spdx_license(comp),
            "copyrightText": "NOASSERTION",
        }
        sums = [
            {"algorithm": _ALG[h["alg"]], "checksumValue": h["content"]}
            for h in comp.get("hashes", [])
            if h.get("alg") in _ALG
        ]
        if sums:
            pkg["checksums"] = sums
        if comp.get("purl"):
            pkg["externalRefs"] = [
                {"referenceCategory": "PACKAGE-MANAGER", "referenceType": "purl", "referenceLocator": comp["purl"]}
            ]
        return pkg

    root_pkg = package(root, "SPDXRef-RootPackage")
    root_pkg["supplier"] = f"Organization: {MANUFACTURER_NAME} ({CONTACT_EMAIL})"
    packages.append(root_pkg)
    if root.get("bom-ref"):
        ids[root["bom-ref"]] = "SPDXRef-RootPackage"
    for i, comp in enumerate(_walk(doc.get("components", []))):
        spdx_id = f"SPDXRef-Package-{i}"
        packages.append(package(comp, spdx_id))
        if comp.get("bom-ref"):
            ids[comp["bom-ref"]] = spdx_id

    rels = [
        {
            "spdxElementId": "SPDXRef-DOCUMENT",
            "relationshipType": "DESCRIBES",
            "relatedSpdxElement": "SPDXRef-RootPackage",
        }
    ]
    for dep in doc.get("dependencies", []):
        src = ids.get(dep.get("ref", ""))
        for target in dep.get("dependsOn", []):
            if src and target in ids:
                rels.append({"spdxElementId": src, "relationshipType": "DEPENDS_ON", "relatedSpdxElement": ids[target]})

    moment = datetime.fromisoformat(meta.get("timestamp", "1970-01-01T00:00:00+00:00").replace("Z", "+00:00"))
    created = moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    serial = doc["serialNumber"].removeprefix("urn:uuid:")
    return {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": f"{root['name']}-{root.get('version', '')}",
        "documentNamespace": f"{PRODUCT_URL}/spdx/{root['name']}-{root.get('version', '')}-{serial}",
        "creationInfo": {
            "created": created,
            "creators": [f"Organization: {MANUFACTURER_NAME} ({CONTACT_EMAIL})", "Tool: sbom_enrich.py"],
        },
        "packages": packages,
        "relationships": rels,
    }


def validate(doc: dict) -> str:
    """Validate against the bundled CycloneDX 1.6 schema when the library is present."""
    try:
        from cyclonedx.schema import SchemaVersion
        from cyclonedx.validation.json import JsonStrictValidator
    except ImportError:
        return "schema validation skipped (cyclonedx-python-lib not installed)"
    err = JsonStrictValidator(SchemaVersion.V1_6).validate_str(json.dumps(doc))
    if err is not None:
        raise SystemExit(f"CycloneDX 1.6 schema validation failed: {err}")
    return "valid CycloneDX 1.6"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("input")
    ap.add_argument("--kind", choices=sorted(PRODUCTS), required=True)
    ap.add_argument("--version", required=True, help="Release version without the leading v")
    ap.add_argument("--pip-report", help="Output of pip install --report, source of archive hashes")
    ap.add_argument("--timestamp", help="ISO 8601 time to stamp, the release commit date")
    ap.add_argument("--spdx-out", help="Also write an SPDX 2.3 JSON derived from the result")
    ap.add_argument("--min-components", type=int, default=1)
    args = ap.parse_args()

    path = Path(args.input)
    doc = json.loads(path.read_text(encoding="utf-8"))
    if doc.get("specVersion") != "1.6":
        raise SystemExit(f"{path}: specVersion is {doc.get('specVersion')!r}, expected 1.6")
    doc = enrich(doc, args.kind, args.version, args.pip_report, args.timestamp)
    cov = coverage(doc)
    if cov["components"] < args.min_components:
        raise SystemExit(f"{path}: only {cov['components']} components, refusing an empty inventory")
    verdict = validate(doc)
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    if args.spdx_out:
        Path(args.spdx_out).write_text(
            json.dumps(to_spdx(doc), indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )

    line = (
        f"| {args.kind} | {cov['components']} | {cov['purl']} | {cov['licenses']} | "
        f"{cov['hashes']} | {cov['supplier']} | {verdict} |"
    )
    print(line)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
