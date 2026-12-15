// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// @ts-nocheck
import { describe, expect, it } from 'vitest';
import { classesFor, costLabel, countByStatus, filterCandidates, isTerminalRun, safeAcceptIds, toSuggestion } from '../lib';
import { emptyClass, synonymsToText, textToSynonyms } from '../AiProfilesDialog';

const cand = (o = {}) => ({
  id: 'c1', type: 'area', page: 1, points: [{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 10, y: 10 }], value: 12.5, unit: 'm2', count: null,
  annotation: 'Lawn', group_name: 'Lawn', confidence: 0.9, review_status: 'proposed', class_key: 'lawn', legend_label: 'Lawn',
  match: 'fill', stage: 'vector', reason: 'fill matches legend', unsure: false, unsure_reasons: [], depth_m: null, volume_m3: null, ...o,
});

describe('ai takeoff review helpers', () => {
  const list = [
    cand({ id: 'a' }),
    cand({ id: 'b', unsure: true, confidence: 0.3 }),
    cand({ id: 'c', value: null }),
    cand({ id: 'd', review_status: 'confirmed' }),
    cand({ id: 'e', review_status: 'rejected' }),
  ];

  it('bulk accept never includes unsure rows, decided rows or rows without a quantity', () => {
    expect(safeAcceptIds(list)).toEqual(['a']);
  });

  it('filters match what the reviewer sees', () => {
    expect(filterCandidates(list, 'unsure').map((c) => c.id)).toEqual(['b']);
    expect(filterCandidates(list, 'decided').map((c) => c.id)).toEqual(['d', 'e']);
    expect(filterCandidates(list, 'confident').map((c) => c.id)).toEqual(['a', 'c']);
    expect(filterCandidates(list, 'all')).toHaveLength(5);
  });

  it('counts per state', () => {
    expect(countByStatus(list)).toEqual({ proposed: 3, confirmed: 1, rejected: 1, unsure: 1 });
  });

  it('only classes whose geometry fits can be chosen for a candidate', () => {
    const profile = { classes: [{ key: 'lawn', geometry: 'area' }, { key: 'wall', geometry: 'length' }, { key: 'light', geometry: 'count' }] };
    expect(classesFor(profile, cand()).map((k) => k.key)).toEqual(['lawn']);
    expect(classesFor(profile, cand({ type: 'distance' })).map((k) => k.key)).toEqual(['wall']);
    expect(classesFor(profile, cand({ type: 'count' })).map((k) => k.key)).toEqual(['light']);
    expect(classesFor(undefined, cand())).toEqual([]);
  });

  it('terminal run states stop the polling', () => {
    expect(isTerminalRun('review')).toBe(true);
    expect(isTerminalRun('undone')).toBe(true);
    expect(isTerminalRun('reading')).toBe(false);
  });

  it('cost label is honest about tiny amounts', () => {
    expect(costLabel(0)).toBe('$0.00');
    expect(costLabel(0.004)).toBe('< $0.01');
    expect(costLabel(1.236)).toBe('$1.24');
  });

  it('the canvas suggestion carries the server id so a decision reaches the row', () => {
    const s = toSuggestion(cand({ id: 'xyz' }), 'run1', 'AI');
    expect(s.id).toBe('aip_run1_xyz');
    expect(s.serverId).toBe('xyz');
    expect(s.suggested).toBe(true);
    expect(s.group).toBe('AI');
    expect(s.label).toBe('12.50 m2');
    expect(toSuggestion(cand({ type: 'count', count: 5, value: 5, unit: 'pcs' }), 'r', 'g').label).toBe('5 pcs');
    expect(toSuggestion(cand({ value: null }), 'r', 'g').label).toBe('');
  });

  it('profile editor text helpers', () => {
    expect(textToSynonyms(' lawn, turf ,, sod ')).toEqual(['lawn', 'turf', 'sod']);
    expect(synonymsToText(['a', 'b'])).toBe('a, b');
    expect(emptyClass().geometry).toBe('area');
  });
});
