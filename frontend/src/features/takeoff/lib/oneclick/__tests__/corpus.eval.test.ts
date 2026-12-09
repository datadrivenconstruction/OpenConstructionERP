import { appendFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { evaluate, pct, reliability } from './corpus';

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
      console.log('RELIABILITY', given ? 'given' : 'estimated', JSON.stringify(reliability(ok).map((b) => ({ ...b, meanConfidence: +b.meanConfidence.toFixed(3), meanIou: +b.meanIou.toFixed(3), shareGood: +b.shareGood.toFixed(3) }))));
      // Confidence must never promise more than the outcome delivers, and must rank outcomes:
      // bins at 0.85 and above are all-good, and the weakest answers sit in the lowest bins.
      const bins = reliability(ok);
      for (const b of bins) if (b.n >= 5) expect(b.meanConfidence).toBeLessThanOrEqual(b.meanIou + 0.02);
      for (const b of bins) if (b.lo >= 0.85) expect(b.shareGood).toBe(1);
      const low = ok.filter((r) => r.confidence < 0.65), mid = ok.filter((r) => r.confidence >= 0.65);
      expect(low.reduce((a, r) => a + r.iou, 0) / Math.max(1, low.length)).toBeLessThanOrEqual(mid.reduce((a, r) => a + r.iou, 0) / mid.length);
      console.log('BAD', JSON.stringify(bad.map((b) => [b.seed, b.kind, b.ok, +b.iou.toFixed(3), b.reason, b.nested])));
      if (process.env.ONECLICK_LEDGER) appendFileSync(process.env.ONECLICK_LEDGER, JSON.stringify(summary) + '\n');
      // Bar for shipping behind the flag: geometry within a few percent of truth on the
      // synthetic corpus, and no high-confidence answer that is badly wrong.
      expect(summary.solved).toBeGreaterThanOrEqual(given ? 0.99 : 0.97);
      expect(summary.iouMedian).toBeGreaterThanOrEqual(0.99);
      expect(summary.iouP10).toBeGreaterThanOrEqual(0.97);
      expect(summary.errP95Pct).toBeLessThanOrEqual(3);
      expect(summary.highConfidenceBad).toBe(0);
      expect(summary.allRoomsRecall).toBeGreaterThanOrEqual(given ? 0.97 : 0.95);
      expect(summary.allRoomsExtraPerSheet).toBeLessThanOrEqual(0.5);
      expect(summary.p95Ms).toBeLessThan(250);
    });
  }
});
