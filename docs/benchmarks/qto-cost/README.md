# Quantities to cost benchmark

An open, reproducible measurement of the path an estimate takes: a drawing or a model, its quantities, the bill
lines and the money. Anyone can run it on a laptop with the repository and its Python dependencies; no database,
no converter, no network.

## What is measured

Two lanes share one pricing engine (`backend/app/modules/design/model_pricing.py`) and one price fixture.

| Lane | Input | Path |
|---|---|---|
| IFC | A synthetic building written as IFC4 text | the platform's STEP reader, elements stored as the model store keeps them, priced by class-to-rate mappings |
| PDF | A synthetic vector sheet | the production vector path; symbol search from one seed box per class, room area from one click per room, wall runs from the shipped distance finder |

For every scene and bill position:

- **coverage**: share of truth positions that got a priced line with a non-zero quantity;
- **quantity error** and **cost error**: `|got - truth| / truth` per position, and on the scene total;
- **lines without source**: share of non-empty lines whose provenance does not name the elements, the cost row
  with its database and rate, the rule (mapping) code and version, and the engine;
- **deterministic**: the same scene priced again with the elements shuffled and the mappings reversed gives the same
  output hash.

Truth is computed from the generator's parameters (wall length x height minus openings, slab area x thickness,
symbol instances placed, room polygons drawn), never read back from the file the pipeline reads.

## Inputs and their licences

| Input | Where | Licence and provenance |
|---|---|---|
| IFC buildings | `backend/tests/takeoff_eval/building.py` | generated, CC0-1.0 |
| Vector sheets | `backend/tests/takeoff_eval/scene.py` | generated, CC0-1.0 |
| Price fixture | `backend/tests/takeoff_eval/cost_fixture/prices.json` | fictional rates written for this benchmark, CC0-1.0 |
| Mappings | `backend/tests/takeoff_eval/cost_fixture/mappings_*.json` | written for this benchmark, CC0-1.0 |

IFC presets model the defects real files have: `clean`, `mm` (lengths in millimetres), `missing_qto` (about one
element in seven without a quantity set), `dup` (about one element in twenty exported twice). Real files may be added
to the slot `backend/tests/takeoff_eval/real/` only with a truth file whose `license` is `own` or `CC0-1.0`.

Seeds are split: `dev` (11, 12, 13) for tuning, `holdout` (5001, 5002) only for reporting.

## Reproduce

```
cd backend
pip install -e .
python -m tests.takeoff_eval cost --split holdout --label my-run --report ../docs/benchmarks/qto-cost/results
```

Options: `--lanes ifc` or `--lanes pdf`, `--seeds 1` for a quick run, `--ifc-mappings mappings_ifc_naive.json` for the
baseline mappings, `--json out.json` for every position of every scene, `--ledger` to append the summary to
`backend/tests/takeoff_eval/ledger.jsonl`. `python -m tests.takeoff_eval gen-ifc --preset dup --seed 11 --out dir`
writes one building and its truth for inspection in any IFC viewer.

The gate `backend/tests/modules/takeoff/test_cost_benchmark.py` runs a reduced suite in CI.

## Results

One page per release in [`results/`](results/). A release runs both splits with `--label <version>-dev` and
`--label <version>-holdout --ledger`.
