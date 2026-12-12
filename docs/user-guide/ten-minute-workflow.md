# Ten minutes from project to priced, exported estimate

One path through the platform, start to finish, on a demo project that already ships with every fresh install. Follow it once and you have touched every step a real estimate goes through. Each step names the page to open and what you should see; the pages linked at the end go deeper.

Time budget: about ten minutes. You need an installed copy (see [Getting started](../getting-started.md)) and the demo login.

## The path

1. **Sign in (1 min).** Open the app and sign in with the demo account from the install page. The dashboard shows a next-step strip at the top: it always points at the one thing still missing, for example loading a cost database or creating a first project.
2. **Open a demo project (1 min).** Go to Projects and open the Berlin residential demo, "Wohnanlage Berlin-Mitte". A demo project already holds a priced bill, so you can see a finished result before you build your own. The project page lists its estimates, tenders and schedule.
3. **Open the bill of quantities (1 min).** Open the estimate "Kostenberechnung nach DIN 276". Sections group positions; each position has a quantity, a unit and a unit rate, and its total is quantity times rate.
4. **Change a quantity and a price (1 min).** Click a quantity cell, type a new number and press Enter. Do the same with a unit rate. The position total, the section subtotal and the grand total follow at once.
5. **Add a position from a cost base (2 min).** Add a position under a section and search the cost database for a rate (for example "concrete C30/37"). Pick a result: the description, unit and rate fill in, and you only enter the quantity. If no cost database is loaded yet, the dashboard strip sends you to the cost import page first.
6. **Check the estimate (1 min).** Open the validation panel. The traffic-light checks list positions with a missing quantity or rate, duplicates and out-of-range rates, with a jump to each row. Fix one and watch the quality score move.
7. **Add the money around the work (1 min).** Open the markups panel: overhead, profit, tax and contingency are applied on top of the direct cost and shown as separate lines before the grand total.
8. **Export (1 min).** Open the Export menu of the bill and download the PDF. The cost summary with the totals is the last page. The same menu offers Excel, CSV, GAEB and BC3. If you imported a client spreadsheet, "Client workbook, priced" returns that file with your quantities and prices written into it.
9. **Carry on (1 min, read only).** The same project feeds tendering (package the scope and compare bids), the programme and cost control. They are listed under "Where next".

## What you now know

- Where a project, its estimates and their positions live.
- That every total is derived: change a quantity or a rate and everything above it recalculates.
- Where rates come from (the cost bases), how problems are flagged (validation) and how a result leaves the platform (export).

## Using your own data instead of the demo

Create a project (set the region, currency and classification first), create an estimate in it, then either type positions in, paste them from a spreadsheet, import a client file (Excel, GAEB, BC3) or take quantities off a drawing or model. From step 5 the path is the same.

## Where next

- [Quantity takeoff](./quantity-takeoff.md): measure from drawings and models.
- [Estimating and the bill of quantities](./estimating-and-boq.md): sections, assemblies, markups, allowances.
- [The validation pipeline](./validation.md): the checks behind step 6.
- [Tendering and bid comparison](./tendering-and-bids.md): the next stage after step 8.
- [Planning and cost control](./planning-and-cost-control.md): programme and earned value.
