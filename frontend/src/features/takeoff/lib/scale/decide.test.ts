// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { decideScale, snapRatio, type ScaleSignal, type SignalKind } from './decide';

const sig = (kind: SignalKind, ratio: number, confidence = 0.9, region?: string): ScaleSignal => ({ kind, ratio, confidence, region });

describe('decideScale', () => {
  it('two independent signals agree -> apply with evidence', () => {
    const d = decideScale([sig('printed_note', 100), sig('dimension', 101.5, 0.8)]);
    expect([d.decision, d.reason, d.ratio]).toEqual(['apply', 'agree', 100]);
    expect(d.agreeing).toEqual(['printed_note', 'dimension']);
    expect(d.confidence).toBeGreaterThan(0.97);
  });
  it('same kind twice is not agreement', () => {
    const d = decideScale([sig('printed_note', 100, 0.7), sig('printed_note', 100, 0.7)]);
    expect([d.decision, d.reason]).toEqual(['ask', 'low_confidence']);
  });
  it('single strong signal is a suggestion', () => {
    expect(decideScale([sig('printed_note', 50, 0.95)]).reason).toBe('single_signal');
  });
  it('conflict asks with both choices', () => {
    const d = decideScale([sig('printed_note', 50, 0.95), sig('dimension', 100)]);
    expect([d.decision, d.reason, d.choices.map((c) => c.ratio)]).toEqual(['ask', 'conflict', [50, 100]]);
  });
  it('majority of independent kinds beats an outlier', () => {
    const d = decideScale([sig('printed_note', 100), sig('scale_bar', 100), sig('dimension', 50, 0.8)]);
    expect([d.decision, d.reason, d.ratio, d.choices.length]).toEqual(['apply', 'agree_over_minority', 100, 2]);
  });
  it('several views ask', () => {
    const d = decideScale([sig('printed_note', 50, 0.95, 'v1'), sig('printed_note', 20, 0.95, 'v2')]);
    expect([d.decision, d.reason]).toEqual(['ask', 'multiple_views']);
  });
  it('not to scale', () => {
    expect(decideScale([], { nts: true }).reason).toBe('not_to_scale');
    expect(decideScale([sig('printed_note', 20, 0.95)], { nts: true }).decision).toBe('ask');
    expect(decideScale([sig('printed_note', 20), sig('scale_bar', 20)], { nts: true }).decision).toBe('apply');
  });
  it('nothing found keeps', () => {
    expect(decideScale([])).toMatchObject({ decision: 'keep', reason: 'no_signals' });
  });
  it('a human calibration is kept unless strongly contradicted', () => {
    expect(decideScale([sig('printed_note', 100)], { humanRatio: 100 }).decision).toBe('keep');
    expect(decideScale([], { humanRatio: 75 }).reason).toBe('manual_no_evidence');
    expect(decideScale([sig('printed_note', 100, 0.7)], { humanRatio: 50 }).decision).toBe('keep');
    const strong = decideScale([sig('printed_note', 100), sig('dimension', 100)], { humanRatio: 50 });
    expect([strong.decision, strong.reason, strong.conflictsWithHuman]).toEqual(['ask', 'conflict_with_manual', true]);
  });
  it('ignores malformed signals', () => {
    expect(decideScale([sig('printed_note', -5), sig('bogus' as SignalKind, 100), sig('printed_note', 100, 1.5)]).decision).toBe('keep');
  });
  it('snapRatio', () => {
    expect([snapRatio(101.9), snapRatio(51.2), snapRatio(48.7), snapRatio(333), snapRatio(0)]).toEqual([100, 50, 48, 333, 0]);
  });
});
