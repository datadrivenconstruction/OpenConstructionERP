// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Synthetic A0 sheet with 300k+ segments: build cost and per-move snap cost. */
import { describe, expect, it } from 'vitest';
import { OP } from './extract';
import { buildVectorSheet } from './sheet';

function syntheticSheet(target: number) {
  let s = 987654321;
  const rnd = () => ((s = (s * 1664525 + 1013904223) >>> 0) / 2 ** 32);
  const W = 3370, H = 2384; // A0 in pt
  const fn: number[] = [];
  const args: unknown[] = [];
  let segs = 0;
  while (segs < target) {
    // a hatch/room cluster: closed polygon + 40 parallel hatch lines + one arc
    const x = rnd() * (W - 80), y = rnd() * (H - 80);
    const d: number[] = [0, x, y, 1, x + 60, y, 1, x + 60, y + 40, 1, x, y + 40, 4];
    segs += 4;
    for (let k = 0; k < 40; k++) {
      d.push(0, x + k * 1.5, y, 1, x + k * 1.5 + 8, y + 40);
      segs++;
    }
    d.push(0, x, y, 2, x + 10, y + 30, x + 50, y + 30, x + 60, y);
    segs += 8;
    fn.push(OP.constructPath);
    args.push([OP.stroke, [new Float32Array(d)], null]);
  }
  // a few sheet-spanning lines (frame, grid)
  const g: number[] = [];
  for (let i = 0; i < 30; i++) g.push(0, i * 110, 0, 1, i * 110 + 5, H);
  fn.push(OP.constructPath);
  args.push([OP.stroke, [new Float32Array(g)], null]);
  return { fn, args, W, H };
}

describe('vector layer performance (300k+ segments)', () => {
  it('builds fast and answers snap queries well inside a 60 fps frame', () => {
    const { fn, args, W, H } = syntheticSheet(300_000);
    const t0 = performance.now();
    const sheet = buildVectorSheet(fn, args, [1, 0, 0, 1, 0, 0], { width: W, height: H });
    const build = performance.now() - t0;
    expect(sheet.count).toBeGreaterThan(300_000);

    let s = 42;
    const rnd = () => ((s = (s * 1664525 + 1013904223) >>> 0) / 2 ** 32);
    const times: number[] = [];
    for (let i = 0; i < 2000; i++) {
      const p = { x: rnd() * W, y: rnd() * H };
      const t = performance.now();
      sheet.snap(p, { radius: 12 / 0.5, anchor: { x: p.x - 30, y: p.y + 10 } });
      times.push(performance.now() - t);
    }
    times.sort((a, b) => a - b);
    const p50 = times[1000]!, p99 = times[1980]!;
    // eslint-disable-next-line no-console
    console.log(`[vector perf] segments=${sheet.count} build(extract+index)=${build.toFixed(0)}ms snap p50=${p50.toFixed(3)}ms p99=${p99.toFixed(3)}ms max=${times[1999]!.toFixed(3)}ms`);
    expect(p99).toBeLessThan(4); // a quarter of a 16.7 ms frame
    expect(build).toBeLessThan(8000);
  });
});
