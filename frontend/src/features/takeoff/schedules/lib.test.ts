// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import {
  buildApplyBody,
  canApply,
  citesToMatches,
  confidenceTone,
  filterSheets,
  groupProposals,
  linksTo,
  markKey,
  parseQuantity,
  sheetKinds,
  tagFor,
  uncertainColumns,
  withColumnRole,
} from './lib';
import type { Proposal, Schedule, SheetLink, SheetNode } from './types';

const prop = (over: Partial<Proposal> = {}): Proposal => ({
  id: 'a1b2',
  type: 'boq_position',
  status: 'proposed',
  source_kind: 'door',
  description: 'Door D01',
  quantity: 3,
  confidence: 0.9,
  warnings: [],
  citations: [],
  ...over,
});

const sheet = (over: Partial<SheetNode> = {}): SheetNode => ({
  page: 1, width: 100, height: 100, kind: 'plan', kind_confidence: 1,
  number: { value: 'A-101', box: [] }, title: { value: 'FIRST FLOOR PLAN', box: [] },
  revision: null, scale: null, date: null, schedule_ids: [], source: 'text', words: 1, ...over,
});

describe('citesToMatches', () => {
  it('maps a box to the viewer space and numbers the hits', () => {
    const m = citesToMatches([{ page: 2, box: [10, 20, 30, 40], text: 'D01' }]);
    expect(m).toEqual([{ page: 2, index: 0, box: { minX: 10, minY: 20, maxX: 30, maxY: 40 }, snippet: 'D01' }]);
  });
  it('drops degenerate, non-finite and page-less cites and merges repeats', () => {
    const c = (page: number, box: number[]) => ({ page, box: box as [number, number, number, number], text: 'x' });
    const m = citesToMatches([
      c(1, [5, 5, 5, 9]), c(1, [0, 0, NaN, 3]), c(0, [0, 0, 1, 1]), c(1.5, [0, 0, 1, 1]),
      c(3, [1, 1, 2, 2]), c(3, [1, 1, 2, 2]), c(3, [1, 1, 2, 3]),
    ]);
    expect(m.map((x) => x.index)).toEqual([0, 1]);
    expect(m).toHaveLength(2);
  });
});

describe('plan tags', () => {
  it('compares marks the way the server does', () => {
    expect(markKey('d-01')).toBe(markKey('D01'));
    expect(markKey('D 01.')).toBe('D01');
    const tags = { D01: { mark: 'D01', counted: 3, uncertain: 0, hits: [] } };
    expect(tagFor(tags, 'd-01')?.counted).toBe(3);
    expect(tagFor(tags, '')).toBeUndefined();
    expect(tagFor(tags, 'W01')).toBeUndefined();
  });
});

describe('sheet graph helpers', () => {
  const sheets = [sheet(), sheet({ page: 2, kind: 'schedule', number: { value: 'A-601', box: [] }, title: { value: 'SCHEDULES', box: [] } }), sheet({ page: 3, kind: 'zzz' })];
  it('filters by text and kind, lists kinds in drawing order', () => {
    expect(filterSheets(sheets, 'a-601', null).map((s) => s.page)).toEqual([2]);
    expect(filterSheets(sheets, '', 'plan').map((s) => s.page)).toEqual([1]);
    expect(filterSheets(sheets, '  ', null)).toHaveLength(3);
    expect(sheetKinds(sheets)).toEqual(['plan', 'schedule', 'zzz']);
  });
  it('lists each referring sheet once', () => {
    const l = (page: number, target: number | null): SheetLink => ({
      page, box: [0, 0, 1, 1], text: 't', kind: 'callout', target_sheet: 'A-501', detail: '3', target_page: target,
    });
    expect(linksTo([l(1, 3), l(1, 3), l(2, 3), l(2, null)], 3).map((x) => x.page)).toEqual([1, 2]);
  });
});

describe('proposals', () => {
  it('parses quantities with a decimal comma and rejects junk', () => {
    expect(parseQuantity('12,5')).toBe(12.5);
    expect(parseQuantity(' 7 ')).toBe(7);
    for (const bad of ['', '-1', '1e3', 'abc', '1.2.3', '9999999999']) expect(parseQuantity(bad)).toBeNull();
  });
  it('cannot apply notes, applied rows, or rows with no quantity', () => {
    expect(canApply(prop(), {}, {})).toBe(true);
    expect(canApply(prop({ type: 'note' }), {}, {})).toBe(false);
    expect(canApply(prop(), { a1b2: 'pos' }, {})).toBe(false);
    expect(canApply(prop({ quantity: null }), {}, {})).toBe(false);
    expect(canApply(prop({ quantity: null }), {}, { a1b2: '4' })).toBe(true);
    expect(canApply(prop(), {}, { a1b2: 'x' })).toBe(false);
  });
  it('sends only typed quantities and skips what cannot be applied', () => {
    const ps = [prop(), prop({ id: 'b', quantity: null }), prop({ id: 'c', type: 'note' })];
    const body = buildApplyBody('boq', null, ['a1b2', 'b', 'c', 'nope'], ps, {}, { b: '2,5' });
    expect(body).toEqual({ boq_id: 'boq', parent_id: null, items: [{ proposal_id: 'a1b2' }, { proposal_id: 'b', quantity: 2.5 }] });
  });
  it('groups by source in estimator order', () => {
    const g = groupProposals([prop({ source_kind: 'finish' }), prop({ source_kind: 'door' }), prop({ source_kind: 'zz' }), prop({ source_kind: 'hardware' })]);
    expect(g.map((x) => x.kind)).toEqual(['door', 'hardware', 'finish', 'zz']);
  });
  it('bands confidence', () => {
    expect([0.95, 0.7, 0.2].map(confidenceTone)).toEqual(['high', 'medium', 'low']);
  });
});

describe('column mapping', () => {
  const s = {
    columns: [
      { index: 0, header: 'MARK', role: 'mark', confidence: 0.9, unit: null, alternatives: [], cite: null, source: 'header' },
      { index: 1, header: 'W', role: 'width', confidence: 0.4, unit: null, alternatives: [], cite: null, source: 'header' },
      { index: 2, header: '?', role: null, confidence: 0, unit: null, alternatives: [], cite: null, source: 'position' },
    ],
  } as unknown as Schedule;
  it('moves a role away from the column that held it', () => {
    expect(withColumnRole(s, undefined, 2, 'mark')).toEqual({ '0': '', '2': 'mark' });
    expect(withColumnRole(s, { '0': '' }, 2, 'mark')).toEqual({ '0': '', '2': 'mark' });
    expect(withColumnRole(s, undefined, 1, '')).toEqual({ '1': '' });
  });
  it('flags columns without a confident role', () => {
    expect(uncertainColumns(s)).toEqual([1, 2]);
  });
});
