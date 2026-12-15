#!/usr/bin/env bash
# Generate the release SBOMs: CycloneDX 1.6 and SPDX 2.3 for the backend, the frontend
# and the desktop shell. Run from the root of the source tree to describe.
#
#   scripts/sbom_generate.sh <outdir> <version> [iso-timestamp]
#
# Tools (CI installs them, pinned, nothing here is a runtime dependency):
#   cyclonedx-py   cyclonedx-bom==7.3.1
#   npx            @cyclonedx/cyclonedx-npm@7.0.1
#   cargo-cyclonedx 0.5.10
# Set SBOM_ONLY="backend frontend desktop" to build a subset.
set -euo pipefail

OUT=$(mkdir -p "${1:?output directory}" && cd "$1" && pwd)
VERSION=${2:?release version without the leading v}
STAMP=${3:-$(git log -1 --format=%cI)}
ENRICH="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/sbom_enrich.py"
ONLY=${SBOM_ONLY:-"backend frontend desktop"}
PY=${PYTHON:-python3}

want() { case " $ONLY " in *" $1 "*) return 0 ;; *) return 1 ;; esac; }
finish() { # kind, extra enrich args
  local kind=$1
  shift
  "$PY" "$ENRICH" "$OUT/sbom-$kind.cdx.json" --kind "$kind" --version "$VERSION" \
    --timestamp "$STAMP" --spdx-out "$OUT/sbom-$kind.spdx.json" "$@"
}

if want backend; then
  # A fresh environment holding only what `pip install openconstructionerp` pulls in,
  # so the dev extra and the build tooling are not in the inventory. The pip report
  # records the exact archive each package came from, which is where hashes come from.
  VENV=$(mktemp -d)/venv
  "$PY" -m venv "$VENV"
  "$VENV/bin/pip" install -q --report "$OUT/.pip-report.json" -e ./backend
  cyclonedx-py environment "$VENV/bin/python" --pyproject backend/pyproject.toml \
    --mc-type application --sv 1.6 --of JSON -o "$OUT/sbom-backend.cdx.json"
  finish backend --pip-report "$OUT/.pip-report.json" --min-components 50
  rm -f "$OUT/.pip-report.json"
fi

if want frontend; then
  # Straight from package-lock.json, production dependencies only: no install needed.
  (cd frontend && npx --yes @cyclonedx/cyclonedx-npm@7.0.1 --package-lock-only --omit dev \
    --flatten-components --spec-version 1.6 --mc-type application --of JSON \
    -o "$OUT/sbom-frontend.cdx.json")
  finish frontend --min-components 50
fi

if want desktop; then
  (cd desktop/src-tauri && cargo cyclonedx --format json --spec-version 1.6 \
    --override-filename sbom-desktop-raw)
  mv desktop/src-tauri/sbom-desktop-raw.json "$OUT/sbom-desktop.cdx.json"
  finish desktop --min-components 50
fi

ls -l "$OUT"
