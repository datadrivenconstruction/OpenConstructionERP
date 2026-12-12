# South Africa: payment, escalation, preference scoring and contractor grading

Written specification with one worked example per rule. The examples are run as tests (`backend/tests/unit/test_sa_worked_examples.py`), so a number on this page that stops matching the code fails the build. Where a rule cannot be written down from a source we have read, the section says so.

Sources used: the Preferential Procurement Policy Framework Act 5 of 2000 and its 2022 Regulations (National Treasury); the Construction Industry Development Board Act 38 of 2000 and the CIDB grading schedule revised on 7 October 2019; Statistics South Africa release P0151.1, Construction Material Price Indices; the contract price adjustment provisions of the JBCC Principal Building Agreement and the SAICE General Conditions of Contract. We have not had the text of the JBCC agreement in front of us; the JBCC clause references in the code are marked "not checked against the published agreement".

## 1. Escalation (CPAP, the Haylett formula)

**Rule.** The value of work certified in the period, less the amounts the provisions exclude, is adjusted by

`(1 - x) * V * (a * L/Lo + b * P/Po + c * M/Mo + d * F/Fo - 1)`

with `a + b + c + d = 1` (labour, plant, work-group material index, fuel) and `x` the portion not subject to adjustment (0.15 where the contract data names no other figure). `Lo`, `Po`, `Mo`, `Fo` are the indices at the base month the contract data names. The material index is a Stats SA P0151.1 work-group index.

**In the platform.** Regime `za_cpap_haylett` in the contracts module; index series in the price index module.

**Worked example.** Value subject to adjustment V = R2,000,000. Weights: labour 0.30, plant 0.10, material 0.40, fuel 0.20. Indices, base to current: labour 100 to 108, plant 100 to 102, material 100 to 106, fuel 100 to 115. Changes: 8%, 2%, 6%, 15%. Weighted change = 0.30 x 0.08 + 0.10 x 0.02 + 0.40 x 0.06 + 0.20 x 0.15 = 0.080. Adjustment = 0.85 x 2,000,000 x 0.080 = **R136,000.00** payable to the contractor. If the indices fall, the result is negative and is deducted.

## 2. Preference point scoring (PPPFA)

**Rule.** Two systems. Up to and including R50 million tender value: 80/20, 80 points for price and 20 for specific goals. Above R50 million: 90/10. Price points `Ps = W * (1 - (Pt - Pmin) / Pmin)`, where W is 80 or 90, Pt the price of the tender under consideration and Pmin the lowest acceptable tender. The award goes to the highest total of price and preference points. The platform caps preference points at the system's weight and gives no negative price points.

**In the platform.** The `pppfa/score` route of the South Africa module (`oe_sa_pack`).

**Worked example (80/20).** Lowest acceptable tender R10,000,000. Bidder A: R10,500,000 with 18 preference points. Price points = 80 x (1 - 0.05) = 76.00; total 94.00. Bidder B: R10,000,000 with 12 preference points: 80.00 + 12.00 = 92.00. A wins although B is cheaper.

**Worked example (90/10).** Estimated value R80,000,000, lowest acceptable tender R70,000,000, bidder at R73,500,000 with 8 preference points: 90 x 0.95 = 85.50, total 93.50.

**Open.** The 2022 Regulations score "specific goals" the organ of state sets, not only B-BBEE level. The platform takes the preference points as input and does not derive them from a B-BBEE certificate.

## 3. Contractor grading (CIDB)

**Rule.** A contractor is registered in a grade (1 to 9) and a class of work (CE civil, GB general building, EB, EP, ME, SB-SQ). The grade limits the tender value the contractor may bid for. Indicative ceilings from the October 2019 schedule: grade 1 R500,000; 2 R1 million; 3 R3 million; 4 R6 million; 5 R10 million; 6 R20 million; 7 R60 million; 8 R200 million; 9 no upper limit.

**In the platform.** The `cidb/grades` route of the South Africa module. The ceilings are indicative: confirm a contractor's standing in the CIDB Register of Contractors.

**Worked example.** A general building tender of R8,000,000 can be bid by grade 5 and above (R10 million ceiling), not by grade 4 (R6 million).

**Open.** The two rules that would check grade against tender value are listed in the rule pack as planned, not built.

## 4. Payment certificate (JBCC)

**Status: not specified, not built.** The order in which a JBCC interim certificate adds and subtracts (valuation of work, materials on and off site, retention, escalation, discount, VAT, amounts previously certified) is set by the agreement, and the edition and its clause numbers differ between editions. We cannot write the order from a source we have read, and a certificate that is calculated in the wrong order shows a wrong amount of money. The contract defaults record the figures we could source (payment period, retention release with the final certificate) and mark the clause numbers as not checked.

To close this we need, from someone holding the agreement: the edition, the list of lines of an interim certificate in the order the agreement states them, the clause for each, and one real or anonymised certificate with the figures. With that the order is written as a contract profile on the neutral payment certificate engine, with one worked example, as for the other countries.
