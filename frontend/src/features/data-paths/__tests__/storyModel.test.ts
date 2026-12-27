import { describe, expect, it } from 'vitest';

import type { FlowCard, FlowModel } from '../flowModel';
import { needText } from '../flowModel';
import { findGaps, findUnchecked, gapOf, liveCards, moduleNames } from '../storyModel';

const card = (over: Partial<FlowCard>): FlowCard => ({
  id: 'p',
  direction: 'in',
  module: 'oe_boq',
  moduleLabel: 'BOQ',
  entityLabel: 'Positions',
  count: 10,
  value: null,
  valueText: null,
  isMoney: false,
  state: 'ok',
  staleCount: null,
  staleLabel: null,
  need: null,
  needText: null,
  importance: 'high',
  importanceLabel: 'High',
  breaksText: null,
  active: true,
  href: '/boq',
  tone: '',
  sentence: '',
  ...over,
});

const model = (inputs: FlowCard[], outputs: FlowCard[] = [], hasProject = true): FlowModel => ({
  module: 'oe_contracts',
  moduleLabel: 'Contracts',
  why: null,
  declared: true,
  hasProject,
  currency: 'EUR',
  inputs,
  outputs,
  entities: [],
  params: [],
  tone: '',
});

describe('storyModel', () => {
  it('an empty critical input is a gap, an empty supporting one is not', () => {
    const gaps = findGaps(
      model([card({ id: 'a', count: 0, importance: 'supporting' }), card({ id: 'b', count: 0, importance: 'critical' })]),
    );
    expect(gaps.map((g) => [g.card.id, g.kind])).toEqual([['b', 'empty']]);
  });

  it('a path no record needs, or needs yet, is not a gap', () => {
    for (const need of ['not_applicable', 'not_yet_due', 'met'] as const) {
      expect(gapOf(card({ count: 0, need, importance: 'critical' }), true)).toBeNull();
    }
  });

  it('a record that misses its link is a gap even when others have theirs', () => {
    expect(gapOf(card({ count: 0, need: 'missing' }), true)).toBe('missing');
    expect(gapOf(card({ count: 5, need: 'missing' }), true)).toBe('missing');
  });

  it('a path that could not be checked is neither a gap nor all clear', () => {
    const m = model([
      card({ id: 'need', count: 0, need: 'unknown', importance: 'critical' }),
      card({ id: 'state', count: null, state: 'unknown' }),
      card({ id: 'minor', count: null, state: 'unknown', importance: 'supporting' }),
      card({ id: 'fine' }),
    ]);
    expect(findGaps(m)).toEqual([]);
    expect(findUnchecked(m).map((c) => c.id)).toEqual(['need', 'state']);
    expect(findUnchecked(model([card({ need: 'unknown' })], [], false))).toEqual([]);
  });

  it('names the three answers apart', () => {
    const t = ((_key: string, o: { defaultValue: string; count?: number }) => o.defaultValue.replace('{{count}}', String(o.count))) as never;
    expect(needText(t, { need: 'not_applicable', count: 0 })).toBe('Not applicable');
    expect(needText(t, { need: 'not_yet_due', count: 0 })).toBe('Not yet due');
    expect(needText(t, { need: 'missing', count: 3, missing_count: 2 })).toBe('Missing: 2');
    expect(needText(t, { need: 'unknown', count: 0 })).toBe('Could not be checked');
    expect(needText(t, { need: 'met', count: 3 })).toBeNull();
    expect(needText(t, { need: null, count: 0 })).toBeNull();
  });

  it('without a project nothing is empty, broken links still are gaps', () => {
    expect(gapOf(card({ count: 0 }), false)).toBeNull();
    expect(gapOf(card({ state: 'broken' }), false)).toBe('broken');
  });

  it('stale copies are named before they are read as fine', () => {
    expect(gapOf(card({ staleCount: 3 }), true)).toBe('stale');
  });

  it('orders gaps critical first and live cards skip empty ones', () => {
    const m = model([card({ id: 'h', count: 0 })], [card({ id: 'c', direction: 'out', count: 0, importance: 'critical' })]);
    expect(findGaps(m).map((g) => g.card.id)).toEqual(['c', 'h']);
    expect(liveCards([card({ id: 'x', count: 0 }), card({ id: 'y', count: 4 })], true).map((c) => c.id)).toEqual(['y']);
  });

  it('names each module once and counts the rest', () => {
    const cards = ['A', 'B', 'B', 'C', 'D'].map((l, i) => card({ id: String(i), moduleLabel: l }));
    expect(moduleNames(cards)).toEqual({ names: ['A', 'B', 'C'], more: 1 });
  });
});
