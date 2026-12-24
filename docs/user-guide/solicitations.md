# Solicitations, offers and bid bonds

One record for each bid invitation before a project exists: the decision to bid, the offers, the awards by lot, your pre-bid estimate, the bid bonds and how much surety capacity they take.

Open **Commercial**, **Solicitations** (`/tendering/solicitations`). The menu entry appears in Advanced mode.

## Record a solicitation

1. Enter **Title**, **Owner** and **Currency**, then press **New solicitation**.
2. Press **Approve estimating** to allow estimating time on it. This is not yet a decision to bid.
3. Press **Bid** or **No bid**. **No bid** needs a **Reason**.
4. Set **Our result** when you know it.

Above the tabs the page lists what looks wrong in a record, for example the same bidder entered twice, several offers with the same rank or a bond that expires before the bid validity. When the server refuses an action, a message says why.

## Offers and awards

On the **Offers** tab enter the **Proponent**, **Amount** and **Rank**, tick **Our offer** for your own, and press **Save**. Leave the amount empty if it is unknown. Amounts are read by your number format, so `1.250` is one thousand two hundred and fifty in a German format and 1.25 in a US one; text that is not a number cannot be saved. The page shows the lowest submitted amount.

Under **Awards by lot** enter the lot and the awardee. Saving a lot that already has an award asks for confirmation and changes the name; the recorded amount, date and notes stay. Each award has a **Delete** button. Award either the whole solicitation (lot left empty) or separate lots, not both.

## Pre-bid estimate

1. After estimating is approved, press **New revision** on the **Estimate** tab.
2. Add lines with type, description, unit, quantity and unit cost, or an amount. Lines without a price are counted as **Unpriced lines**. A line of a draft revision can be removed with **Delete**.
3. Press **Approve**. Then choose a project and press **Carry into project** to create a bill of quantities from the revision.

When carrying over:

- The project must use the currency of the estimate. The project list shows each project's currency.
- If lines have no price, tick **Carry the lines without a price at zero** first.
- A line keeps its quantity and unit cost. An amount that they do not reproduce becomes one lump sum.
- A solicitation is carried once. If that bill of quantities is deleted, a new revision can be carried.
- A solicitation that is lost, cancelled or not bid is refused.

After the carry-over the solicitation counts as awarded, and **Bid** and **No bid** can no longer be changed.

## Bid bonds and surety capacity

On the **Bid bonds** tab:

1. Add a surety program: **Surety**, **Aggregate limit**, **Single-job limit**, **Capacity confirmed on**, **Credit line** (guarantees issued under that line count as used capacity), then **Add surety program**. A confirmation older than 90 days is marked **Confirmation is stale**.
2. Register a bond: reference, surety (same currency as the solicitation), amounts, **Premium**, **Reserved**, expiry date, then **Register bid bond**. The reserved amount counts against capacity; if you leave it empty, the face amount counts.
3. When the bond can come back, press **Request release**. Capacity returns only after you press **Surety confirmed release**. Flags point at bonds that expired, expire before the bid validity or need a release review.

## Who can do what

- Viewers read everything in the module.
- Editors also create and change: solicitations, **Approve estimating**, the bid decision, **Our result**, offers, estimate revisions and their lines, **Carry into project**, surety programs, bonds and **Request release**.
- Managers and administrators also approve a pre-bid estimate (**Approve**), record, change and delete awards, confirm a release (**Surety confirmed release**) and delete estimate lines. For everyone else these buttons are disabled and say who can use them.

Solicitations belong to the organisation, not to one project, so they are not limited by project membership.

## Limits

- Saving a bond that takes a program over its aggregate limit asks for confirmation. After **Save anyway**, **Over-committed by** replaces **Available**.
- The single-job limit is compared with the bid amount (the contract value), not the bond face. A larger bid asks for confirmation and is marked; without a bid amount the page says the limit was not checked.
- Viewers see the forms, but the bond and surety program buttons are disabled and say why.
