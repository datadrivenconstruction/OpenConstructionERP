// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction

/** Pure state and drawing for the symbol-search review: one example in, every
 *  occurrence out as candidates the estimator accepts or drops in bulk.
 *  Coordinates are PDF points (top-left page space), like stored measurements. */

export type SymbolTier = 'exact' | 'probable' | 'review';

export interface SymbolHit {
  x: number;
  y: number;
  bbox_x0: number;
  bbox_y0: number;
  bbox_x1: number;
  bbox_y1: number;
  quad: number[][];
  rotation_deg: number;
  mirrored: boolean;
  scale: number;
  confidence: number;
  is_seed: boolean;
  group: SymbolTier;
}

export interface SymbolSearchResponse {
  page: number;
  hits: SymbolHit[];
  groups: { id: SymbolTier; count: number; min_confidence: number; hits: number[] }[];
  seed_found: boolean;
  seed_bbox: number[] | null;
  note: string | null;
}

export const TIERS: SymbolTier[] = ['exact', 'probable', 'review'];

export interface SymbolReview {
  page: number;
  hits: SymbolHit[];
  /** Indices the estimator keeps. Exact + probable start on, "review" starts off. */
  included: ReadonlySet<number>;
  /** Index under the keyboard/pointer cursor, highlighted on the sheet. */
  focus: number | null;
}

export function startReview(res: SymbolSearchResponse): SymbolReview {
  const included = new Set<number>();
  res.hits.forEach((h, i) => {
    if (h.group !== 'review') included.add(i);
  });
  return { page: res.page, hits: res.hits, included, focus: res.hits.length ? 0 : null };
}

export function toggleHit(r: SymbolReview, i: number): SymbolReview {
  const next = new Set(r.included);
  if (next.has(i)) next.delete(i);
  else next.add(i);
  return { ...r, included: next };
}

export function setTier(r: SymbolReview, tier: SymbolTier, on: boolean): SymbolReview {
  const next = new Set(r.included);
  r.hits.forEach((h, i) => {
    if (h.group !== tier) return;
    if (on) next.add(i);
    else next.delete(i);
  });
  return { ...r, included: next };
}

export function tierCounts(r: SymbolReview): Record<SymbolTier, { total: number; included: number }> {
  const out = {
    exact: { total: 0, included: 0 },
    probable: { total: 0, included: 0 },
    review: { total: 0, included: 0 },
  };
  r.hits.forEach((h, i) => {
    out[h.group].total += 1;
    if (r.included.has(i)) out[h.group].included += 1;
  });
  return out;
}

/** Hits ordered the way the list shows them: tier, then top-to-bottom, left-to-right. */
export function displayOrder(hits: SymbolHit[]): number[] {
  const rank: Record<SymbolTier, number> = { exact: 0, probable: 1, review: 2 };
  return hits
    .map((_, i) => i)
    .sort((a, b) => {
      const ha = hits[a]!;
      const hb = hits[b]!;
      return rank[ha.group] - rank[hb.group] || ha.y - hb.y || ha.x - hb.x || a - b;
    });
}

/** Next focus in display order; wraps. */
export function moveFocus(r: SymbolReview, delta: number): SymbolReview {
  const order = displayOrder(r.hits);
  if (!order.length) return r;
  const at = r.focus == null ? -1 : order.indexOf(r.focus);
  const to = (at + delta + order.length * 2) % order.length;
  return { ...r, focus: order[to]! };
}

/** The points a confirmed count is stored with: kept hits only, stable order. */
export function includedPoints(r: SymbolReview): { x: number; y: number }[] {
  return displayOrder(r.hits)
    .filter((i) => r.included.has(i))
    .map((i) => ({ x: r.hits[i]!.x, y: r.hits[i]!.y }));
}

/** Weakest kept match: a count is as trustworthy as its worst member. */
export function worstIncludedConfidence(r: SymbolReview): number | null {
  let lo: number | null = null;
  r.included.forEach((i) => {
    const c = r.hits[i]?.confidence;
    if (c != null && (lo == null || c < lo)) lo = c;
  });
  return lo;
}

export interface ReviewPalette {
  kept: string;
  dropped: string;
  focus: string;
  badgeBg: string;
  badgeFg: string;
}

export const DEFAULT_PALETTE: ReviewPalette = {
  kept: '#16a34a',
  dropped: '#9ca3af',
  focus: '#2563eb',
  badgeBg: '#16a34a',
  badgeFg: '#ffffff',
};

/** Paint every candidate on the sheet: kept ones in a solid outline with a running
 *  number (the count badge), dropped ones faint and dashed, the focused one ringed. */
export function drawSymbolReview(
  ctx: CanvasRenderingContext2D,
  r: SymbolReview,
  page: number,
  dpr: number,
  zoom: number,
  palette: ReviewPalette = DEFAULT_PALETTE,
): void {
  if (r.page !== page) return;
  const k = dpr * zoom;
  const order = displayOrder(r.hits);
  let n = 0;
  ctx.save();
  ctx.setLineDash([]);
  for (const i of order) {
    const h = r.hits[i]!;
    const kept = r.included.has(i);
    if (kept) n += 1;
    const q = h.quad.length === 4 ? h.quad : null;
    ctx.beginPath();
    if (q) {
      ctx.moveTo(q[0]![0]! * k, q[0]![1]! * k);
      for (let j = 1; j < 4; j++) ctx.lineTo(q[j]![0]! * k, q[j]![1]! * k);
      ctx.closePath();
    } else {
      ctx.rect(h.bbox_x0 * k, h.bbox_y0 * k, (h.bbox_x1 - h.bbox_x0) * k, (h.bbox_y1 - h.bbox_y0) * k);
    }
    const col = kept ? palette.kept : palette.dropped;
    ctx.globalAlpha = kept ? 0.14 : 0.06;
    ctx.fillStyle = col;
    ctx.fill();
    ctx.globalAlpha = kept ? 1 : 0.7;
    ctx.strokeStyle = col;
    ctx.lineWidth = (kept ? 1.6 : 1.1) * dpr;
    ctx.setLineDash(kept ? [] : [4 * dpr, 3 * dpr]);
    ctx.stroke();
    ctx.setLineDash([]);
    if (kept) {
      const rad = 7 * dpr;
      const bx = h.bbox_x1 * k;
      const by = h.bbox_y0 * k;
      ctx.globalAlpha = 1;
      ctx.fillStyle = palette.badgeBg;
      ctx.beginPath();
      ctx.arc(bx, by, rad, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = palette.badgeFg;
      ctx.font = `600 ${8.5 * dpr}px sans-serif`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(String(n), bx, by + 0.5 * dpr);
    }
  }
  if (r.focus != null && r.hits[r.focus]) {
    const h = r.hits[r.focus]!;
    const pad = 5 * dpr;
    ctx.globalAlpha = 1;
    ctx.strokeStyle = palette.focus;
    ctx.lineWidth = 2.4 * dpr;
    ctx.strokeRect(h.bbox_x0 * k - pad, h.bbox_y0 * k - pad, (h.bbox_x1 - h.bbox_x0) * k + 2 * pad, (h.bbox_y1 - h.bbox_y0) * k + 2 * pad);
  }
  ctx.restore();
}
