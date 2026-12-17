/**
 * Gross profit of a bill, read from its markups.
 *
 * Markup is taken on cost, gross profit (margin) on the selling price:
 * cost 100 with 25% markup sells at 125, a gross profit of 25 / 125 = 20%.
 * Tax is not revenue, so tax markups never enter the selling price here.
 */

export interface GrossProfit {
  /** Direct cost of the works. */
  cost: number;
  /** Selling price before tax: cost plus every non-tax markup. */
  sell: number;
  /** sell - cost. */
  margin: number;
  /** margin / sell x 100; null when there is nothing to sell yet. */
  gpPercent: number | null;
  /** margin / cost x 100; null without a cost. */
  markupPercent: number | null;
}

export function grossProfit(cost: number, nonTaxMarkups: number): GrossProfit {
  const sell = cost + nonTaxMarkups;
  const margin = sell - cost;
  return {
    cost,
    sell,
    margin,
    gpPercent: sell > 0 ? (margin / sell) * 100 : null,
    markupPercent: cost > 0 ? (margin / cost) * 100 : null,
  };
}

/**
 * The total markup on cost a target gross profit needs: g / (1 - g).
 * A 25% gross profit needs 33.33% markup. Null for a target outside 0..100 (exclusive of 100).
 */
export function markupForTargetGp(targetGpPercent: number): number | null {
  if (!Number.isFinite(targetGpPercent) || targetGpPercent < 0 || targetGpPercent >= 100) return null;
  const g = targetGpPercent / 100;
  return (g / (1 - g)) * 100;
}
