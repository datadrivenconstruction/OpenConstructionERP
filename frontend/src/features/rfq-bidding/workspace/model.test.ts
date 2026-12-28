// The worked example of backend/tests/modules/rfq_bidding/test_request_workspace_math.py:
// 1.1 is 1,000 (concrete 60 and crew 40 of every 100), 1.2 is 400 (a roofer), 1.3 is 600 (no resources).

import { describe, expect, it } from 'vitest';
import type { WorkspaceNode } from './api';
import {
  addItems,
  billStatus,
  draftProblem,
  draftedQuantities,
  indexBill,
  lineQuantity,
  moveLine,
  pickItems,
  portionSum,
  pruneDrafts,
  rowId,
  toPayload,
  visibleRows,
  type Draft,
} from './model';

const part = (key: string, category: string, unit: string, norm: string, quantity: string, cost: string) => ({
  key,
  name: `Name ${key}`,
  category,
  unit,
  norm,
  quantity,
  cost,
});

function nodes(): WorkspaceNode[] {
  const line = (id: string, unit: string, quantity: string, total: string): WorkspaceNode => ({
    id,
    parent_id: 's1',
    ordinal: id,
    description: `Line ${id}`,
    is_line: true,
    requestable: true,
    unit,
    quantity,
    total,
  });
  return [
    { id: 's1', ordinal: '1', description: 'Shell', is_line: false },
    {
      ...line('1.1', 'm3', '10', '1000.00'),
      components: [part('con', 'material', 'm3', '1', '10', '60'), part('crew', 'labor', 'h', '2', '20', '40')],
    },
    { ...line('1.2', 'm2', '4', '400.00'), components: [part('roof', 'subcontractor', 'm2', '1', '4', '100')] },
    line('1.3', 'm2', '50', '600.00'),
  ];
}

const NONE = new Set<string>();
const draft = (id: string, kind: Draft['kind'] = 'rfq'): Draft => ({
  id,
  kind,
  title: id,
  deadline: '',
  contactIds: [],
  lines: [],
});
const index = indexBill({ nodes: nodes() });
const pick = (ids: string[], drafts: Draft[], kinds: ReadonlySet<string> = NONE, bill = index) =>
  pickItems(ids, bill, draftedQuantities(drafts, bill), kinds);
const status = (drafts: Draft[], bill = index) => billStatus(bill, draftedQuantities(drafts, bill));

describe('coverage', () => {
  it('reads sixty percent for the concrete of one line and the whole of another', () => {
    const bill = nodes();
    bill[1]!.components![0]!.requested = '10';
    bill[1]!.components![0]!.requested_by = [0];
    const withRfq = indexBill({ nodes: bill });
    const paint = addItems(draft('paint', 'tender_package'), pick([rowId('1.3')], [], NONE, withRfq).items);
    const s = status([paint], withRfq);
    expect([s.valueTotal, s.valueRequested, s.percent]).toEqual(['2000.00', '1200.00', 60]);
    expect(s.lines).toEqual({ total: 3, full: 1, partial: 1, open: 1, notCounted: 0 });
    expect(s.rows.get('s1')).toEqual({ share: 0.6, state: 'partial', excess: false });
  });
});

describe('moving rows into a draft', () => {
  it('takes a section as its lines, and a second time nothing', () => {
    const a = addItems(draft('a'), pick([rowId('s1')], []).items);
    expect(a.lines.map((l) => [l.key, l.portions[l.key]])).toEqual([
      ['1.1', '10'],
      ['1.2', '4'],
      ['1.3', '50'],
    ]);
    expect(status([a]).percent).toBe(100);
    expect(pick([rowId('s1')], [a])).toEqual({ items: [], skipped: 3 });
  });

  it('takes only the chosen kinds of resource out of a section', () => {
    const { items } = pick([rowId('s1')], [], new Set(['material', 'labor']));
    expect(items.map((i) => i.resourceKey)).toEqual(['con', 'crew']);
  });

  it('takes the crew that is left when the concrete is requested elsewhere', () => {
    const concrete = addItems(draft('a'), pick([rowId('1.1', 'con')], []).items);
    expect(pick([rowId('s1')], [concrete]).items[0]).toEqual({
      positionId: '1.1',
      resourceKey: 'crew',
      quantity: '20',
    });
  });

  it('takes a covered line picked on purpose and reports the excess', () => {
    const a = addItems(draft('a'), pick([rowId('1.3')], []).items);
    const b = addItems(draft('b'), pick([rowId('1.3')], [a]).items);
    const s = status([a, b]);
    expect(s.excesses.map((e) => [e.node.id, e.part.full, e.part.requested])).toEqual([['1.3', 50, 100]]);
    expect(s.valueRequested).toBe('600.00');
  });

  it('splits a quantity: what one request leaves is what the next one takes', () => {
    const a = addItems(draft('a'), pick([rowId('1.3')], []).items);
    a.lines[0]!.quantity = '20';
    const rest = pick([rowId('1.3')], [a]).items;
    expect(rest[0]!.quantity).toBe('30');
    const s = status([a, addItems(draft('b'), rest)]);
    expect([s.excesses.length, s.lines.full]).toEqual([0, 1]);
  });

  it('gives a tender package the quantity of the bill whatever was typed', () => {
    const a = addItems(draft('a'), pick([rowId('1.3')], []).items);
    a.lines[0]!.quantity = '20';
    expect(status([{ ...a, kind: 'tender_package' }]).lines.full).toBe(1);
  });

  it('merges one resource of many lines into one request line', () => {
    const a = addItems(draft('a'), [
      { positionId: 'p1', resourceKey: 'con', quantity: '1.5' },
      { positionId: 'p2', resourceKey: 'con', quantity: '2.25' },
    ]);
    expect(a.lines).toHaveLength(1);
    expect(portionSum(a.lines[0]!)).toBe('3.75');
  });

  it('moves a line between drafts', () => {
    const a = addItems(draft('a'), pick([rowId('1.3')], []).items);
    const [from, to] = moveLine([a, draft('b')], 'a', '1.3', 'b');
    expect([from!.lines.length, to!.lines.length]).toEqual([0, 1]);
  });

  it('keeps a typed quantity when the moved line meets its own kind', () => {
    const a = addItems(draft('a'), pick([rowId('1.3')], []).items);
    a.lines[0]!.quantity = '20';
    const b = addItems(draft('b'), pick([rowId('1.3')], [a]).items);
    const [, to] = moveLine([a, b], 'a', '1.3', 'b');
    expect(to!.lines.map(lineQuantity)).toEqual(['50']);
  });

  it('says so when an RFQ gets longer than the server takes', () => {
    const lines = Array.from({ length: 2001 }, (_, i) => ({ positionId: `p${i}`, resourceKey: null, quantity: '1' }));
    expect(draftProblem(addItems(draft('a'), lines))).toBe('size');
    expect(draftProblem(addItems(draft('a', 'tender_package'), lines))).toBeNull();
  });
});

describe('drafts kept from before', () => {
  it('lose the rows the bill no longer holds', () => {
    const a = addItems(draft('a'), pick([rowId('s1')], []).items);
    const smaller = indexBill({ nodes: nodes().filter((n) => n.id !== '1.2') });
    const out = pruneDrafts([a], smaller);
    expect([out.dropped, out.drafts[0]!.lines.map((l) => l.key)]).toEqual([1, ['1.1', '1.3']]);
  });

  it('are sent with the typed quantity on an RFQ only', () => {
    const a = addItems(draft('a'), pick([rowId('1.3')], []).items);
    a.lines[0]!.quantity = '20';
    expect(toPayload(a).lines[0]).toMatchObject({ quantity: '20', portions: [{ position_id: '1.3', quantity: '50' }] });
    expect(toPayload({ ...a, kind: 'tender_package' }).lines[0]).not.toHaveProperty('quantity');
  });
});

describe('the tree', () => {
  const rows = (expanded: string[], search = '', kinds: ReadonlySet<string> = NONE, drafts: Draft[] = [], openOnly = false) =>
    visibleRows(index, new Set(expanded), { search, kinds, openOnly }, status(drafts)).map((r) => r.id);

  it('shows open branches only, and finds a resource inside a closed line', () => {
    expect(rows([])).toEqual(['n:s1']);
    expect(rows(['n:s1', 'n:1.1'])).toEqual(['n:s1', 'n:1.1', 'c:1.1:con', 'c:1.1:crew', 'n:1.2', 'n:1.3']);
    expect(rows([], 'name crew')).toEqual(['n:s1', 'n:1.1', 'c:1.1:crew']);
  });

  it('hides lines that are done or have no resource of the chosen kind', () => {
    expect(rows(['n:s1'], '', new Set(['subcontractor']))).toEqual(['n:s1', 'n:1.2']);
    const a = addItems(draft('a'), pick([rowId('1.3')], []).items);
    expect(rows(['n:s1'], '', NONE, [a], true)).toEqual(['n:s1', 'n:1.1', 'n:1.2']);
  });

  it('works through 5,000 lines without an avoidable wait', () => {
    const many: WorkspaceNode[] = [{ id: 's', ordinal: '1', description: 'All', is_line: false }];
    for (let i = 0; i < 5000; i += 1) {
      many.push({
        id: `p${i}`,
        parent_id: 's',
        ordinal: `1.${i}`,
        description: `Line ${i}`,
        is_line: true,
        requestable: true,
        unit: 'm2',
        quantity: '3',
        total: '30.00',
        components: [part('board', 'material', 'm2', '1', '3', '6'), part('fix', 'labor', 'h', '1', '3', '4')],
      });
    }
    const big = indexBill({ nodes: many });
    const a = addItems(draft('a'), pick([rowId('s')], [], new Set(['material']), big).items);
    expect(a.lines).toHaveLength(1);
    expect(portionSum(a.lines[0]!)).toBe('15000');
    const s = status([a], big);
    expect([s.percent, s.lines.partial]).toEqual([60, 5000]);
    expect(visibleRows(big, new Set(['n:s']), { search: '', kinds: NONE, openOnly: false }, s)).toHaveLength(5001);
  });
});
