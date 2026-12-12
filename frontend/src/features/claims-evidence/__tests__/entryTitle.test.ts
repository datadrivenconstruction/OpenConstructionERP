import { describe, expect, it } from 'vitest';
import { entryTitle, humanize } from '../entryLabel';

describe('entryTitle', () => {
  it('never shows a raw dotted event name', () => {
    const e = { kind: 'boq.boq.created', title: 'boq.boq.created' };
    expect(entryTitle(e, humanize(e.kind))).toBe('Boq Boq Created');
  });
  it('handles entity type plus event name', () => {
    const e = { kind: 'boq.boq.created', title: 'boq.boq boq.boq.created' };
    expect(entryTitle(e, 'Boq Boq Created')).toBe('Boq Boq Created');
  });
  it('keeps a real title', () => {
    expect(entryTitle({ kind: 'rfi', title: 'RFI-12 Slab edge' }, 'Rfi')).toBe('RFI-12 Slab edge');
  });
});
