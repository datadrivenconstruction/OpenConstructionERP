import { describe, expect, it, vi } from 'vitest';
import {
  displayOrder,
  drawSymbolReview,
  includedPoints,
  moveFocus,
  setTier,
  startReview,
  tierCounts,
  toggleHit,
  worstIncludedConfidence,
  type SymbolHit,
  type SymbolSearchResponse,
  type SymbolTier,
} from './symbol-review';

const hit = (x: number, y: number, group: SymbolTier, confidence: number): SymbolHit => ({
  x, y, bbox_x0: x - 5, bbox_y0: y - 5, bbox_x1: x + 5, bbox_y1: y + 5,
  quad: [[x - 5, y - 5], [x + 5, y - 5], [x + 5, y + 5], [x - 5, y + 5]],
  rotation_deg: 0, mirrored: false, scale: 1, confidence, is_seed: false, group,
});

const res: SymbolSearchResponse = {
  page: 2,
  hits: [hit(50, 90, 'review', 0.6), hit(10, 10, 'exact', 0.97), hit(30, 10, 'exact', 0.93), hit(20, 40, 'probable', 0.82)],
  groups: [],
  seed_found: true,
  seed_bbox: null,
  note: null,
};

describe('symbol review state', () => {
  it('keeps exact and probable by default and leaves weak matches for a decision', () => {
    const r = startReview(res);
    expect([...r.included].sort()).toEqual([1, 2, 3]);
    expect(tierCounts(r).review).toEqual({ total: 1, included: 0 });
  });

  it('orders by tier then reading order', () => {
    expect(displayOrder(res.hits)).toEqual([1, 2, 3, 0]);
  });

  it('toggles single hits and whole tiers', () => {
    let r = startReview(res);
    r = toggleHit(r, 0);
    expect(r.included.has(0)).toBe(true);
    r = setTier(r, 'exact', false);
    expect(tierCounts(r).exact.included).toBe(0);
    expect(includedPoints(r)).toEqual([{ x: 20, y: 40 }, { x: 50, y: 90 }]);
  });

  it('reports the weakest kept match, null when nothing is kept', () => {
    let r = startReview(res);
    expect(worstIncludedConfidence(r)).toBe(0.82);
    r = setTier(setTier(r, 'exact', false), 'probable', false);
    expect(worstIncludedConfidence(r)).toBeNull();
  });

  it('moves focus in display order and wraps both ways', () => {
    let r = startReview(res);
    expect(r.focus).toBe(0);
    r = moveFocus({ ...r, focus: 1 }, 1);
    expect(r.focus).toBe(2);
    r = moveFocus({ ...r, focus: 0 }, 1);
    expect(r.focus).toBe(1);
    r = moveFocus({ ...r, focus: 1 }, -1);
    expect(r.focus).toBe(0);
  });

  it('handles an empty result', () => {
    const r = startReview({ ...res, hits: [] });
    expect(r.focus).toBeNull();
    expect(moveFocus(r, 1)).toBe(r);
    expect(includedPoints(r)).toEqual([]);
  });
});

describe('drawSymbolReview', () => {
  const ctx = () => {
    const calls: string[] = [];
    const c = new Proxy({} as Record<string, unknown>, {
      get: (_, p: string) => (p === 'save' || p === 'restore' ? vi.fn() : (...a: unknown[]) => void calls.push(`${p}:${a.join(',')}`)),
      set: () => true,
    });
    return { c: c as unknown as CanvasRenderingContext2D, calls };
  };

  it('draws nothing on another page', () => {
    const { c, calls } = ctx();
    drawSymbolReview(c, startReview(res), 1, 1, 1);
    expect(calls).toEqual([]);
  });

  it('numbers only the kept hits', () => {
    const { c, calls } = ctx();
    drawSymbolReview(c, startReview(res), 2, 1, 1);
    expect(calls.filter((s) => s.startsWith('fillText')).map((s) => s.split(',')[0])).toEqual(['fillText:1', 'fillText:2', 'fillText:3']);
  });
});
