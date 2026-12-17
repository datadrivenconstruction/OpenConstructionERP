// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { committedOnly, exportSplit, PROPOSALS_BUCKET, sidebarBucket } from '../lib/takeoff-proposals';
import { countMeasurementsByPage } from '../lib/takeoff-thumbnails';
import { computeGroupSummaries } from '../lib/takeoff-groups';
import type { Measurement } from '../lib/takeoff-types';
import { candidateQuantity, droppedReasons, proposedByClass } from '../ai/lib';
import type { AiCandidate } from '../ai/aiTakeoffApi';

const m = (id: string, over: Partial<Measurement> = {}): Measurement =>
  ({
    id,
    type: 'area',
    points: [{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 10, y: 10 }],
    value: 10,
    unit: 'm2',
    label: '',
    annotation: '',
    page: 2,
    group: 'Lawn',
    ...over,
  }) as Measurement;

describe('proposals stay off every total', () => {
  const list = [m('a'), m('b', { suggested: true, group: 'AI takeoff (unclassified)' }), m('c', { suggested: true })];

  it('page badges count only committed measurements', () => {
    expect(countMeasurementsByPage(committedOnly(list))).toEqual({ 2: 1 });
  });

  it('legend totals exclude proposals', () => {
    const sums = computeGroupSummaries(committedOnly(list), {});
    expect(sums.map((s) => s.name)).toEqual(['Lawn']);
    expect(sums[0]!.count).toBe(1);
  });

  it('BOQ export takes committed rows only', () => {
    expect(committedOnly(list).map((x) => x.id)).toEqual(['a']);
  });

  it('the sidebar files proposals in their own block', () => {
    expect(sidebarBucket(list[0]!)).toBe('Lawn');
    expect(sidebarBucket(list[2]!)).toBe(PROPOSALS_BUCKET);
  });
});

describe('AI review panel helpers', () => {
  const cand = (over: Partial<AiCandidate>): AiCandidate =>
    ({ id: 'x', type: 'area', value: 10, unit: 'm2', review_status: 'proposed', class_key: 'lawn', group_name: 'Lawn', ...over }) as AiCandidate;

  it('shows quantities in the canvas unit system', () => {
    expect(candidateQuantity(cand({}), 'imperial')).toMatch(/^107\.64 (ft²|sq ft|sf)/);
    expect(candidateQuantity(cand({}), 'metric')).toBe('10.00 m²');
  });

  it('groups open proposals by class and sorts drop reasons', () => {
    const groups = proposedByClass([cand({ id: '1' }), cand({ id: '2', class_key: 'deck', group_name: 'Deck' }), cand({ id: '3', review_status: 'rejected' })]);
    expect(groups.map((g) => [g.key, g.ids])).toEqual([['lawn', ['1']], ['deck', ['2']]]);
    expect(droppedReasons({ total: 45, kept: 6, dropped: { tiny: 4, text_box: 30, duplicate: 5 } })).toEqual([
      ['text_box', 30], ['duplicate', 5], ['tiny', 4],
    ]);
  });
});

describe('exportSplit', () => {
  const isAnno = (type: string) => type === 'text';
  it('counts linked rows apart from rows that become new positions', () => {
    const rows = [
      { type: 'area', linkedPositionId: 'p1' },
      { type: 'area' },
      { type: 'distance' },
      { type: 'area', isDeduction: true },
      { type: 'text' },
      { type: 'area', suggested: true },
    ];
    expect(exportSplit(rows, isAnno)).toEqual({ fresh: 2, linked: 1 });
  });
  it('says nothing is new when every row is already linked', () => {
    const rows = Array.from({ length: 5 }, (_, i) => ({ type: 'area', linkedPositionId: `p${i}` }));
    expect(exportSplit(rows, isAnno)).toEqual({ fresh: 0, linked: 5 });
  });
});
