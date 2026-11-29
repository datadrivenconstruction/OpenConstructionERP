// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Per-resource variant summary for the /costs resource table. A component of
// a CWICR rate can be an abstract resource ("ready-mix concrete") that carries
// its concrete price options in ``available_variants`` +
// ``available_variant_stats``; the BOQ picker uses the same payload.

import type { CostVariant, VariantStats } from './api';

export interface ResourceVariantSource {
  available_variants?: CostVariant[] | null;
  available_variant_stats?: VariantStats | null;
}

export interface ResourceVariantSummary {
  count: number;
  min: number;
  max: number;
  /** Mean of the variant prices: the rate an estimate line gets when this
   *  item is added from /costs without a pick (see addToBoqHelpers). */
  mean: number;
  median: number;
  /** Variants sorted by price ascending; ties keep catalogue order. */
  sorted: CostVariant[];
  /** Position in ``sorted`` of the variant whose price the resource's own
   *  unit rate carries, or null when no variant matches it. */
  rateVariantIndex: number | null;
  /** Where the resource's own unit rate falls in ``sorted`` (insertion
   *  index) when no variant matches it; null when there is no rate. */
  rateInsertIndex: number | null;
  commonStart: string;
  /** Factor the source's list was put on the base's price level with, or null. */
  scale: number | null;
}

function samePrice(a: number, b: number): boolean {
  // Catalogue prices are rounded to cents; allow that much drift.
  return Math.abs(a - b) <= Math.max(0.005, Math.abs(b) * 1e-4);
}

function positive(n: unknown): number | null {
  const x = Number(n);
  return Number.isFinite(x) && x > 0 ? x : null;
}

/** Summarise a component's variants, or null when it has fewer than two. */
export function summarizeResourceVariants(
  comp: ResourceVariantSource,
  unitRate: number,
): ResourceVariantSummary | null {
  const raw = Array.isArray(comp.available_variants) ? comp.available_variants : [];
  const valid = raw.filter((v) => v != null && Number.isFinite(Number(v.price)));
  if (valid.length < 2) return null;
  const sorted = valid
    .map((v, i) => ({ v: { ...v, price: Number(v.price) }, i }))
    .sort((a, b) => a.v.price - b.v.price || a.i - b.i)
    .map((x) => x.v);
  const prices = sorted.map((v) => v.price);
  const stats = comp.available_variant_stats ?? null;
  const mid = Math.floor(prices.length / 2);
  const median = prices.length % 2 ? prices[mid]! : (prices[mid - 1]! + prices[mid]!) / 2;
  const mean = prices.reduce((s, p) => s + p, 0) / prices.length;

  let rateVariantIndex: number | null = null;
  let rateInsertIndex: number | null = null;
  if (unitRate > 0) {
    const hit = sorted.findIndex((v) => samePrice(v.price, unitRate));
    if (hit >= 0) rateVariantIndex = hit;
    else {
      const after = sorted.findIndex((v) => v.price > unitRate);
      rateInsertIndex = after < 0 ? sorted.length : after;
    }
  }
  return {
    count: sorted.length,
    // Range from the listed prices so the chip matches the list; the
    // catalogue's min/max stats can sit on another price basis.
    min: prices[0]!,
    max: prices[prices.length - 1]!,
    mean: positive(stats?.mean) ?? mean,
    median: positive(stats?.median) ?? median,
    sorted,
    rateVariantIndex,
    rateInsertIndex,
    commonStart: (stats?.common_start || '').trim(),
    scale: positive(stats?.scale),
  };
}

/** Indices of ``sorted`` to show when the list is clamped to ``limit``: a
 *  window around the item's own rate, else the cheapest ``limit``. */
export function visibleVariantWindow(summary: ResourceVariantSummary, limit: number): [number, number] {
  const n = summary.sorted.length;
  if (n <= limit) return [0, n];
  const anchor = summary.rateVariantIndex ?? summary.rateInsertIndex ?? 0;
  const start = Math.max(0, Math.min(n - limit, anchor - Math.floor(limit / 2)));
  return [start, start + limit];
}
