// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { detectNts, effectiveRatio, parseScaleNotes, tidyEvidence } from './notes';

interface Case { text: string; ratios: number[]; paper?: string; nts?: boolean }
const matrix = JSON.parse(
  readFileSync(resolve(__dirname, '../../../../../../backend/tests/unit/data/scale_notes_matrix.json'), 'utf-8'),
).cases as Case[];

describe('scale note matrix (shared with backend)', () => {
  it.each(matrix.map((c) => [c.text.slice(0, 40) || 'empty', c] as const))('%s', (_n, c) => {
    const found = parseScaleNotes(c.text);
    expect([...new Set(found.map((f) => f.ratio))].sort((a, b) => a - b)).toEqual([...new Set(c.ratios)].sort((a, b) => a - b));
    if (c.paper) expect(new Set(found.map((f) => f.paper))).toEqual(new Set([c.paper]));
    expect(!!detectNts(c.text)).toBe(!!c.nts);
  });

  it('two papers, two notes', () => {
    const f = parseScaleNotes('1:50 @A1  /  1:100 @A3');
    expect(new Set(f.map((x) => `${x.ratio}|${x.paper}`))).toEqual(new Set(['50|A1', '100|A3']));
  });

  it('effectiveRatio rescales for a different paper', () => {
    const a3: [number, number] = [(297 / 25.4) * 72, (420 / 25.4) * 72];
    const a1: [number, number] = [(594 / 25.4) * 72, (841 / 25.4) * 72];
    expect(effectiveRatio(100, 'A1', ...a3)).toEqual({ ratio: 200, rescaled: true });
    expect(effectiveRatio(100, 'A1', ...a1)).toEqual({ ratio: 100, rescaled: false });
    expect(effectiveRatio(100, undefined, ...a1).rescaled).toBe(false);
    expect(effectiveRatio(100, 'A1', 0, 0).rescaled).toBe(false);
  });
});

describe('symbol-font equals in printed notes', () => {
  it('reads "!" as "=" and displays "="', () => {
    const notes = parseScaleNotes('SCALE: 1/4" ! 1\'- 0"');
    const n = notes.find((x) => x.ratio === 48);
    expect(n).toBeTruthy();
    expect(n!.evidence).toBe('1/4" = 1\'-0"');
    expect(tidyEvidence('3/32" \ufffd 1\'-0"')).toBe('3/32" = 1\'-0"');
  });
});
