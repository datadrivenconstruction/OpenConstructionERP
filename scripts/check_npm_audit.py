"""Fail on high or critical `npm audit --json` findings that are not on the ignore list.

Usage: check_npm_audit.py <audit.json> <ignore.txt>
The ignore file holds one advisory id (GHSA-...) per line, each with a comment saying why
it is accepted. `npm audit` has no ignore option of its own.
"""

import json
import sys

BLOCKING = {"high", "critical"}


def main(report_path: str, ignore_path: str) -> int:
    with open(ignore_path, encoding="utf-8") as fh:
        ignored = {ln.split()[0] for ln in fh if ln.strip() and not ln.lstrip().startswith("#")}
    with open(report_path, encoding="utf-8") as fh:
        report = json.load(fh)
    if "error" in report:
        print(f"npm audit failed: {report['error']}")
        return 2
    failures = []
    for name, vuln in report.get("vulnerabilities", {}).items():
        if vuln.get("severity") not in BLOCKING:
            continue
        ids = {v["url"].rsplit("/", 1)[-1] for v in vuln.get("via", []) if isinstance(v, dict) and v.get("url")}
        if ids and ids <= ignored:
            continue
        failures.append(f"{name} ({vuln['severity']}): {', '.join(sorted(ids)) or 'via dependency'}")
    for line in failures:
        print(line)
    print(f"{len(failures)} blocking finding(s), {len(ignored)} advisory id(s) ignored")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
