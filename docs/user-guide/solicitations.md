# Solicitations, offers and bid bonds

One record for each bid invitation before a project exists: the decision to bid, the offers, the awards by lot, your pre-bid estimate, the bid bonds and how much surety capacity they take.

Open **Commercial**, **Solicitations** (`/tendering/solicitations`). The menu entry appears in Advanced mode.

## Record a solicitation

1. Enter **Title**, **Owner** and **Currency**, then press **New solicitation**.
2. Press **Approve estimating** to allow estimating time on it. This is not yet a decision to bid.
3. Press **Bid** or **No bid**. **No bid** needs a **Reason**.
4. Set **Our result** when you know it.

## Offers and awards

On the **Offers** tab enter the **Proponent**, **Amount** and **Rank**, tick **Our offer** for your own, and press **Save**. Leave the amount empty if it is unknown. The page shows the lowest submitted amount. Under **Awards by lot** enter the lot and the awardee; saving the same lot again replaces it.

## Pre-bid estimate

1. After estimating is approved, press **New revision** on the **Estimate** tab.
2. Add lines with type, description, unit, quantity and unit cost, or an amount. Lines without a price are counted as **Unpriced lines**.
3. Press **Approve**. Then choose a project and press **Carry into project** to create a bill of quantities from the revision.

## Bid bonds and surety capacity

On the **Bid bonds** tab:

1. Add a surety program: **Surety**, **Aggregate limit**, **Single-job limit**, **Capacity confirmed on**, then **Add surety program**. A confirmation older than 90 days is marked **Confirmation is stale**.
2. Register a bond: reference, surety (same currency as the solicitation), amounts, **Premium**, **Reserved**, expiry date, then **Register bid bond**. The reserved amount counts against capacity; if you leave it empty, the face amount counts.
3. When the bond can come back, press **Request release**. Capacity returns only after you press **Surety confirmed release**. Flags point at bonds that expired, expire before the bid validity or need a release review.

## Who can do what

Viewers read. Editors and above create and change. Solicitations belong to the organisation, not to one project, so they are not limited by project membership.

## Limits

- Going over an aggregate limit is not blocked: **Available** becomes negative.
- The page does not warn when a bond is larger than the single-job limit. Check it yourself.
- Viewers see the forms, but saving is refused.
