// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { composeMatrix, extractSegments, OP } from './extract';
import { buildIndex, distanceToSegment, SegmentIndex } from './index';
import { buildVectorSheet } from './sheet';
import { findSnap, perpendicularFoot, segmentIntersection } from './snap';
import { SEG_CURVE, SEG_FILL, SEG_STROKE } from './types';

const ID = [1, 0, 0, 1, 0, 0] as const;
const path = (...d: number[]) => [new Float32Array(d)];

function ops(...items: Array<[number, unknown[]]>) {
  return { fn: items.map((i) => i[0]), args: items.map((i) => i[1]) };
}

describe('operator ids', () => {
  it('match the installed pdf.js', async () => {
    const { OPS } = await import('pdfjs-dist/legacy/build/pdf.mjs');
    for (const [k, v] of Object.entries(OP)) expect((OPS as Record<string, number>)[k], k).toBe(v);
  });
});

describe('extractSegments', () => {
  it('turns a stroked polyline into segments', () => {
    const { fn, args } = ops([OP.constructPath, [OP.stroke, path(0, 0, 0, 1, 10, 0, 1, 10, 5), null]]);
    const r = extractSegments(fn, args, ID);
    expect(r.count).toBe(2);
    expect(Array.from(r.coords)).toEqual([0, 0, 10, 0, 10, 0, 10, 5]);
    expect(r.flags[0]! & SEG_STROKE).toBeTruthy();
  });

  it('closePath adds the closing edge and fills are flagged', () => {
    const { fn, args } = ops([OP.constructPath, [OP.fill, path(0, 0, 0, 1, 4, 0, 1, 4, 4, 4), null]]);
    const r = extractSegments(fn, args, ID);
    expect(r.count).toBe(3);
    expect(r.flags[2]! & SEG_FILL).toBeTruthy();
  });

  it('skips clip-only and end-path geometry', () => {
    const { fn, args } = ops(
      [OP.constructPath, [OP.endPath, path(0, 0, 0, 1, 9, 9), null]],
      [OP.constructPath, [OP.clip, path(0, 0, 0, 1, 9, 9), null]],
    );
    expect(extractSegments(fn, args, ID).count).toBe(0);
  });

  it('applies the view transform, cm and form matrices with save/restore', () => {
    // viewport flips y of a 100-high page; cm translates by (5, 0)
    const view = [1, 0, 0, -1, 0, 100] as const;
    const { fn, args } = ops(
      [OP.save, []],
      [OP.transform, [1, 0, 0, 1, 5, 0]],
      [OP.constructPath, [OP.stroke, path(0, 0, 0, 1, 10, 0), null]],
      [OP.restore, []],
      [OP.constructPath, [OP.stroke, path(0, 0, 0, 1, 10, 0), null]],
    );
    const r = extractSegments(fn, args, view);
    expect(Array.from(r.coords)).toEqual([5, 100, 15, 100, 0, 100, 10, 100]);
  });

  it('applies form XObject matrix and restores it', () => {
    const { fn, args } = ops(
      [OP.paintFormXObjectBegin, [[2, 0, 0, 2, 0, 0], null]],
      [OP.constructPath, [OP.stroke, path(0, 0, 0, 1, 3, 0), null]],
      [OP.paintFormXObjectEnd, []],
      [OP.constructPath, [OP.stroke, path(0, 0, 0, 1, 3, 0), null]],
    );
    expect(Array.from(extractSegments(fn, args, ID).coords)).toEqual([0, 0, 6, 0, 0, 0, 3, 0]);
  });

  it('scales stroke width by the CTM', () => {
    const { fn, args } = ops(
      [OP.setLineWidth, [2]],
      [OP.transform, [3, 0, 0, 3, 0, 0]],
      [OP.constructPath, [OP.stroke, path(0, 0, 0, 1, 1, 0), null]],
    );
    expect(extractSegments(fn, args, ID).widths[0]).toBeCloseTo(6);
  });

  it('flattens curves within tolerance and keeps only true ends real', () => {
    const { fn, args } = ops([OP.constructPath, [OP.stroke, path(0, 0, 0, 2, 0, 10, 10, 10, 10, 10, 0), null]]);
    const r = extractSegments(fn, args, ID, { curveTolerance: 0.1 });
    expect(r.count).toBeGreaterThan(4);
    for (let i = 0; i < r.count; i++) expect(r.flags[i]! & SEG_CURVE).toBeTruthy();
    // chord midpoints stay within tolerance of the true curve (t = 0.5 -> y = 7.5)
    let maxX = 0;
    for (let i = 0; i < r.count; i++) maxX = Math.max(maxX, r.coords[i * 4 + 2]!);
    expect(maxX).toBeCloseTo(10);
  });

  it('drops zero-length segments and honours the cap', () => {
    const { fn, args } = ops([
      OP.constructPath,
      [OP.stroke, path(0, 0, 0, 1, 0, 0, 1, 5, 5, 1, 8, 8), null],
    ]);
    expect(extractSegments(fn, args, ID).count).toBe(2);
    const capped = extractSegments(fn, args, ID, { maxSegments: 1 });
    expect(capped.count).toBe(1);
    expect(capped.truncated).toBe(true);
  });

  it('stops on an unknown path opcode instead of misreading coordinates', () => {
    const { fn, args } = ops([OP.constructPath, [OP.stroke, path(0, 0, 0, 1, 5, 5, 9, 1, 9, 9), null]]);
    expect(extractSegments(fn, args, ID).count).toBe(1);
  });

  it('composeMatrix is apply-b-first', () => {
    const m = composeMatrix([2, 0, 0, 2, 0, 0], [1, 0, 0, 1, 3, 4]);
    expect(m).toEqual([2, 0, 0, 2, 6, 8]);
  });
});

function sheetOf(segs: number[][], flagsAll = 0) {
  const flat = new Float32Array(segs.flat());
  const index = SegmentIndex.build(flat, segs.length);
  const flags = new Uint8Array(segs.length).fill(flagsAll | 8 | 16 | SEG_STROKE);
  return { index, flags };
}

describe('SegmentIndex', () => {
  it('query matches a brute-force scan on random data (incl. long diagonals)', () => {
    let s = 12345;
    const rnd = () => ((s = (s * 1664525 + 1013904223) >>> 0) / 2 ** 32);
    const segs: number[][] = [];
    for (let i = 0; i < 3000; i++) {
      const x = rnd() * 1000, y = rnd() * 800;
      const len = i % 50 === 0 ? 900 : rnd() * 20;
      const a = rnd() * Math.PI * 2;
      segs.push([x, y, x + Math.cos(a) * len, y + Math.sin(a) * len]);
    }
    const { index } = sheetOf(segs);
    for (let q = 0; q < 200; q++) {
      const x = rnd() * 1100 - 50, y = rnd() * 900 - 50, r = 3 + rnd() * 25;
      const got = new Set(index.query(x, y, r, 1e9).ids);
      const want = new Set<number>();
      segs.forEach((g, i) => {
        if (distanceToSegment(x, y, g[0]!, g[1]!, g[2]!, g[3]!) <= r) want.add(i);
      });
      expect([...got].sort()).toEqual([...want].sort());
    }
  });

  it('handles empty, degenerate and out of grid queries', () => {
    expect(buildIndex(new Float32Array(0), 0).count).toBe(0);
    const { index } = sheetOf([[5, 5, 5, 5.0001]]);
    expect(index.query(1e6, 1e6, 10).ids).toEqual([]);
    expect(index.query(5, 5, 1).ids).toEqual([0]);
    expect(index.query(5, 5, -1).ids).toEqual([]);
  });

  it('queryRect returns bbox hits only', () => {
    const { index } = sheetOf([[0, 0, 10, 0], [50, 50, 60, 60], [0, 100, 100, 0]]);
    expect(index.queryRect(-1, -1, 12, 1).sort()).toEqual([0, 2]);
  });
});

describe('geometry helpers', () => {
  it('intersection incl. T junction, none for parallel / apart', () => {
    expect(segmentIntersection([0, 0, 10, 10], [0, 10, 10, 0])).toEqual({ x: 5, y: 5 });
    const t = segmentIntersection([0, 0, 10, 0], [5, 0, 5, 7])!;
    expect(t.x).toBeCloseTo(5);
    expect(t.y).toBeCloseTo(0);
    expect(segmentIntersection([0, 0, 10, 0], [0, 1, 10, 1])).toBeNull();
    expect(segmentIntersection([0, 0, 1, 1], [5, 0, 6, -1])).toBeNull();
  });
  it('perpendicular foot only inside the segment', () => {
    expect(perpendicularFoot({ x: 4, y: 9 }, [0, 0, 10, 0])).toEqual({ x: 4, y: 0 });
    expect(perpendicularFoot({ x: 14, y: 9 }, [0, 0, 10, 0])).toBeNull();
  });
});

describe('findSnap', () => {
  const grid = [[0, 0, 100, 0], [0, 0, 0, 100], [100, 0, 100, 100], [0, 100, 100, 100], [-20, 50, 120, 50]];
  const { index, flags } = sheetOf(grid);

  it('prefers endpoint over everything else', () => {
    const h = findSnap(index, flags, { x: 3, y: 2 }, { radius: 8 })!;
    expect(h.kind).toBe('endpoint');
    expect([h.x, h.y]).toEqual([0, 0]);
  });
  it('finds a crossing, midpoint, then nearest-on-line as the radius allows', () => {
    const x = findSnap(index, flags, { x: 2, y: 52 }, { radius: 6 })!;
    expect(x.kind).toBe('intersection');
    expect([x.x, x.y]).toEqual([0, 50]);
    const mid = findSnap(index, flags, { x: 50, y: 3 }, { radius: 6 })!;
    expect(mid.kind).toBe('midpoint');
    const near = findSnap(index, flags, { x: 30, y: 3 }, { radius: 6 })!;
    expect(near.kind).toBe('nearest');
    expect(near.y).toBe(0);
    expect(near.x).toBe(30);
  });
  it('perpendicular needs an anchor and respects kind toggles', () => {
    const k = new Set(['perpendicular'] as const);
    expect(findSnap(index, flags, { x: 30, y: 3 }, { radius: 6, kinds: k })).toBeNull();
    const p = findSnap(index, flags, { x: 30, y: 3 }, { radius: 6, kinds: k, anchor: { x: 30, y: 40 } })!;
    expect(p.kind).toBe('perpendicular');
    expect([p.x, p.y]).toEqual([30, 0]);
  });
  it('returns null outside the radius', () => {
    expect(findSnap(index, flags, { x: 30, y: 25 }, { radius: 6 })).toBeNull();
  });
  it('never snaps to a curve flattening cut', () => {
    const f = new Uint8Array([SEG_STROKE | SEG_CURVE]); // neither end real
    const ix = SegmentIndex.build(new Float32Array([0, 0, 10, 0]), 1);
    const h = findSnap(ix, f, { x: 0.5, y: 0.5 }, { radius: 3, kinds: new Set(['endpoint', 'midpoint']) });
    expect(h).toBeNull();
  });
  it('end to end through buildVectorSheet with a rotated viewport', () => {
    const rot = [0, 1, 1, 0, 0, 0] as const; // swap axes
    const { fn, args } = ops([OP.constructPath, [OP.stroke, path(0, 0, 0, 1, 10, 0), null]]);
    const sheet = buildVectorSheet(fn, args, rot, { width: 50, height: 50 });
    expect(sheet.segment(0)).toEqual([0, 0, 0, 10]);
    const h = sheet.snap({ x: 0.5, y: 9.5 }, { radius: 3 })!;
    expect([h.kind, h.x, h.y]).toEqual(['endpoint', 0, 10]);
  });
});
