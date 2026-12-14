# Quantities to cost benchmark: unreleased-dev

Engine `oe-model-pricing/1`, split `dev`, commit `5ce183faf`, run time 117.43 s.
Truth comes from the generator's geometry; all inputs are generated (CC0-1.0) and the rates are fictional.

## IFC model -> quantities -> cost

Mappings: `mappings_ifc.json`.

| preset | scenes | positions | coverage | qty error median | qty error mean | cost error mean | total cost error | lines without source | deterministic |
|---|---|---|---|---|---|---|---|---|---|
| all | 12 | 72 | 100.0 % | 0.00 % | 4.36 % | 4.36 % | 5.66 % | 0.0 % | 100.0 % |
| clean | 3 | 18 | 100.0 % | 0.00 % | 0.00 % | 0.00 % | 0.00 % | 0.0 % | 100.0 % |
| mm | 3 | 18 | 100.0 % | 0.00 % | 0.00 % | 0.00 % | 0.00 % | 0.0 % | 100.0 % |
| missing_qto | 3 | 18 | 100.0 % | 3.12 % | 12.38 % | 12.38 % | 16.72 % | 0.0 % | 100.0 % |
| dup | 3 | 18 | 100.0 % | 0.00 % | 5.06 % | 5.06 % | 5.91 % | 0.0 % | 100.0 % |

Mean quantity error by position:

| position | qty error mean |
|---|---|
| columns | 4.98 % |
| doors | 1.62 % |
| ext_walls | 5.46 % |
| int_walls | 5.54 % |
| slabs | 7.64 % |
| windows | 0.92 % |

## PDF drawing -> quantities -> cost

Mappings: `mappings_pdf.json`.

| preset | scenes | positions | coverage | qty error median | qty error mean | cost error mean | total cost error | lines without source | deterministic |
|---|---|---|---|---|---|---|---|---|---|
| all | 18 | 144 | 99.3 % | 0.00 % | 19.72 % | 19.72 % | 27.07 % | 0.0 % | 100.0 % |
| clean | 3 | 24 | 100.0 % | 0.00 % | 7.83 % | 7.83 % | 25.08 % | 0.0 % | 100.0 % |
| rot90 | 3 | 24 | 100.0 % | 0.00 % | 17.52 % | 17.52 % | 30.14 % | 0.0 % | 100.0 % |
| imperial | 3 | 24 | 100.0 % | 0.00 % | 17.14 % | 17.14 % | 33.09 % | 0.0 % | 100.0 % |
| noise | 3 | 24 | 95.8 % | 0.00 % | 33.38 % | 33.38 % | 33.32 % | 0.0 % | 100.0 % |
| touching | 3 | 24 | 100.0 % | 0.00 % | 8.21 % | 8.21 % | 21.17 % | 0.0 % | 100.0 % |
| multiscale | 3 | 24 | 100.0 % | 33.33 % | 34.24 % | 34.24 % | 19.61 % | 0.0 % | 100.0 % |

Mean quantity error by position:

| position | qty error mean |
|---|---|
| chiral | 4.76 % |
| column | 9.29 % |
| column_hollow | 3.00 % |
| door | 0.71 % |
| floor_finish | 0.00 % |
| light | 55.74 % |
| light_diag | 57.07 % |
| socket | 3.33 % |
| sprinkler | 18.06 % |
| sprinkler_hollow | 5.00 % |
| switch | 8.89 % |
| triangle | 14.58 % |
| triangle_hollow | 16.15 % |
| wall_run | 64.92 % |
| wc | 0.00 % |

## Reproduce

```
cd backend
python -m tests.takeoff_eval cost --split dev --label unreleased-dev --report ../docs/benchmarks/qto-cost/results
```
