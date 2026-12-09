# US state packs: what exists and how to contribute one

Two state packs ship today: `packs/us-california` and `packs/us-texas`. They are
the two states where the rules that change a construction number differ most
from the national defaults (sales tax on materials versus fixtures, public work
retention caps, payment and lien clocks, prevailing wage). Other states are not
excluded on purpose; they are missing because each state needs its own sourced
legal data, and we do not publish a pack we cannot cite.

State packs sit on top of the national `us-costdata` and US construction packs.
A state pack never repeats national content. It carries only what changes when
the job is in that state.

## What we need from you

For one state, send the data as plain text (a GitHub issue or discussion is
fine). We write the pack code ourselves from your description; we do not take
code, forks or patches. For each topic below give the rule, the statute or
agency citation, the edition or effective date, and any threshold.

1. **Sales and use tax on construction.** State rate, the local add-on ceiling,
   and who owes tax on materials for each contract type (lump sum, separated,
   repair or remodel, residential versus nonresidential). Say where the local
   rate table is published and how often it changes.
2. **Prevailing wage.** Whether the state sets rates or the awarding body does,
   the contract value threshold, the penalty, and the publisher of the schedule.
3. **Retainage.** Cap on public and on private work, the thresholds that change
   the cap, escrow or interest rules, and the release deadline.
4. **Payment and lien clocks.** Days to pay on public and private work, the
   interest rate on late payment, preliminary notice and lien filing deadlines,
   and who must send each notice.
5. **Licensing and registration.** What a contractor must hold to bid, and any
   separate public works registration.

## What a state pack contains

- `pyproject.toml` and `manifest.py`: slug (`us-<state>`), jurisdiction code
  (`US-<state code>`), parent pack. See `docs/partner-packs/MANIFEST_REFERENCE.md`.
- `onboarding.yaml`: the first-login questions whose answers change a number in
  that state (licence, tax position, public or private, agreement date).
- `rule_packs/*.json`: one document per topic above. Each states the standard,
  jurisdiction, edition, issuer, thresholds and the rule ids it enables. Rule ids
  the engine does not define yet are listed under `planned_not_built_rule_ids`
  and move to `enables_rule_ids` only when the rule exists.
- `README.md`: the same content in plain prose, with the citations.

Copy `packs/us-texas` as the shape reference. Every user-visible string goes
through i18n; every rule document is validated by the pack loader in CI.

## Acceptance

A state pack is accepted when each topic has a citation and an edition date,
the rule documents load, the onboarding script renders, and a test shows one
number that differs from the national default (for example the tax owed on the
same lump sum scope in two states).
