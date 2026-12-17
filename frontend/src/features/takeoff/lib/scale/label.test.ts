// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { decideScale, type ScaleSignal } from './decide';
import { scaleChoiceLabel } from './label';

const top = (ratio: number, evidence: string) => {
  const s: ScaleSignal = { kind: 'title_block', ratio, confidence: 0.95, evidence };
  return decideScale([s]).choices[0]!;
};

describe('scaleChoiceLabel', () => {
  it.each([
    [48, `SCALE: 1/4" = 1'-0"`, `1/4" = 1'-0"`, '1:48'],
    [96, `1/8"=1'-0"`, `1/8" = 1'-0"`, '1:96'],
    [240, `1"=20'`, `1" = 20'`, '1:240'],
  ])('imperial note %s', (ratio, ev, primary, small) => {
    const l = scaleChoiceLabel(top(ratio, ev));
    expect(l).toEqual({ primary, ratio: small });
  });
  it('project unit system imperial', () => {
    expect(scaleChoiceLabel(top(48, 'title_block 48'), 'imperial').primary).toBe(`1/4" = 1'-0"`);
  });
  it('metric stays 1:50', () => {
    expect(scaleChoiceLabel(top(50, 'SCALE 1:50'))).toEqual({ primary: '1:50', ratio: null });
  });
});
