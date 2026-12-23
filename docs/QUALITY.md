# Quality evidence

What is measured, where it lives, and how to regenerate it. Nothing here is typed in by hand.

## Module maturity and the "verified by running" matrix

Every module manifest declares `maturity="stable" | "beta" | "experimental"`.
[MODULE_MATURITY.md](MODULE_MATURITY.md) lists every module with its label and the evidence behind it: route
handlers, test files that import the module, test files that call its `/api/v1/<module>` prefix, and browser
(e2e / smoke) specs that name its route. The same numbers are in `docs/generated/module-maturity.json`, whose
`module_count` is the single module count that the README, MODULES.md and the other docs quote.

```
python scripts/module_maturity.py --write    # regenerate the matrix and the count
python scripts/module_maturity.py --check    # the CI guard (repo-hygiene)
python scripts/module_maturity.py --suggest  # label suggested by the evidence, with borderline cases flagged
```

In the module list (Modules, System tab) every card carries its label and no module is hidden for being
experimental; the maturity chips narrow the list to one level. `GET /api/v1/modules/` returns `maturity`
for each module.

## Test coverage

The `Coverage` workflow (`.github/workflows/coverage.yml`) runs the backend unit tree under coverage once a week
(Sunday, 02:50 UTC) and on demand. Each run page carries a summary table; the artifact `backend-coverage-report` holds `coverage.xml`
and the HTML report (kept 30 days).

## Performance results

The reproducible quantity-to-cost benchmark, with its method and the latest dev and holdout results, is in
[benchmarks/qto-cost](benchmarks/qto-cost/README.md).
