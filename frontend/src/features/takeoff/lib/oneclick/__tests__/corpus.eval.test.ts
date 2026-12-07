import { appendFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { evaluate, pct } from './corpus';

const SEEDS = Array.from({ length: 40 }, (_, i) => i + 1);

describe('synthetic corpus', () => {
  for (const given of [true, false]) {
    it(`click accuracy, scale ${given ? 'given' : 'estimated'}`, () => {
      const { results, allRooms } = evaluate(SEEDS, given);
      const ok = results.filter((r) => r.ok);
      const iou = ok.map((r) => r.iou);
      const err = ok.map((r) => r.areaErrPct);
      const high = results.filter((r) => r.ok && r.confidence >= 0.78);
      const highBad = high.filter((r) => r.iou < 0.9);
      const summary = {
        scale: given ? 'given' : 'estimated',
        cases: results.length,
        solved: ok.length / results.length,
        iouMedian: pct(iou, 0.5), iouP10: pct(iou, 0.1), iouMin: Math.min(...iou),
        errMedianPct: pct(err, 0.5), errP95Pct: pct(err, 0.95),
        highConfidence: high.length, highConfidenceBad: highBad.length,
        allRoomsRecall: allRooms.reduce((a, r) => a + r.matched, 0) / allRooms.reduce((a, r) => a + r.truth, 0),
        allRoomsExtraPerSheet: allRooms.reduce((a, r) => a + r.extra, 0) / allRooms.length,
        p95Ms: pct(results.map((r) => r.ms), 0.95),
      };
      console.log('CORPUS', JSON.stringify(summary));
      const bad = results.filter((r) => !r.ok || r.iou < 0.9).slice(0, 12);
      console.log('BAD', JSON.stringify(bad.map((b) => [b.seed, b.kind, b.ok, +b.iou.toFixed(3), b.reason, b.nested])));
      if (process.env.ONECLICK_LEDGER) appendFileSync(process.env.ONECLICK_LEDGER, JSON.stringify(summary) + '\n');
      expect(summary.solved).toBeGreaterThan(0);
    });
  }
});
