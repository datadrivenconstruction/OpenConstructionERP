# Quantities to cost benchmark: unreleased-holdout

Engine `oe-model-pricing/1`, split `holdout`, commit `5ce183faf`, run time 69.86 s.
Truth comes from the generator's geometry; all inputs are generated (CC0-1.0) and the rates are fictional.

## IFC model -> quantities -> cost

Mappings: `mappings_ifc.json`.

| preset | scenes | positions | coverage | qty error median | qty error mean | cost error mean | total cost error | lines without source | deterministic |
|---|---|---|---|---|---|---|---|---|---|
| all | 8 | 48 | 100.0 % | 0.00 % | 4.02 % | 4.02 % | 4.38 % | 0.0 % | 100.0 % |
| clean | 2 | 12 | 100.0 % | 0.00 % | 0.00 % | 0.00 % | 0.00 % | 0.0 % | 100.0 % |
| mm | 2 | 12 | 100.0 % | 0.00 % | 0.00 % | 0.00 % | 0.00 % | 0.0 % | 100.0 % |
| missing_qto | 2 | 12 | 100.0 % | 4.02 % | 11.31 % | 11.31 % | 10.97 % | 0.0 % | 100.0 % |
| dup | 2 | 12 | 100.0 % | 2.78 % | 4.76 % | 4.76 % | 6.53 % | 0.0 % | 100.0 % |

Mean quantity error by position:

| position | qty error mean |
|---|---|
| columns | 7.81 % |
| doors | 0.73 % |
| ext_walls | 3.46 % |
| int_walls | 5.15 % |
| slabs | 6.25 % |
| windows | 0.69 % |

## PDF drawing -> quantities -> cost

Mappings: `mappings_pdf.json`.

| preset | scenes | positions | coverage | qty error median | qty error mean | cost error mean | total cost error | lines without source | deterministic |
|---|---|---|---|---|---|---|---|---|---|
| all | 12 | 96 | 96.9 % | 0.00 % | 13.57 % | 13.57 % | 24.88 % | 0.0 % | 100.0 % |
| clean | 2 | 16 | 100.0 % | 0.00 % | 19.38 % | 19.38 % | 29.46 % | 0.0 % | 100.0 % |
| rot90 | 2 | 16 | 87.5 % | 0.00 % | 7.24 % | 7.24 % | 27.11 % | 0.0 % | 100.0 % |
| imperial | 2 | 16 | 100.0 % | 0.00 % | 7.92 % | 7.92 % | 26.00 % | 0.0 % | 100.0 % |
| noise | 2 | 16 | 93.8 % | 0.00 % | 7.68 % | 7.68 % | 23.54 % | 0.0 % | 100.0 % |
| touching | 2 | 16 | 100.0 % | 0.00 % | 8.47 % | 8.47 % | 29.69 % | 0.0 % | 100.0 % |
| multiscale | 2 | 16 | 100.0 % | 35.06 % | 30.70 % | 30.70 % | 13.46 % | 0.0 % | 100.0 % |

Mean quantity error by position:

| position | qty error mean |
|---|---|
| chiral | 0.00 % |
| column | 5.56 % |
| column_hollow | 1.01 % |
| door | 0.65 % |
| floor_finish | 0.00 % |
| light | 12.82 % |
| light_diag | 27.08 % |
| socket | 0.00 % |
| sprinkler | 0.00 % |
| sprinkler_hollow | 22.22 % |
| switch | 12.50 % |
| triangle | 10.71 % |
| triangle_hollow | 15.00 % |
| wall_run | 61.18 % |
| wc | 6.82 % |

## Reproduce

```
cd backend
python -m tests.takeoff_eval cost --split holdout --label unreleased-holdout --report ../docs/benchmarks/qto-cost/results
```
