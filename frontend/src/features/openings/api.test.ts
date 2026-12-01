// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { groupRegister, isOpenOpening, isOverdueOpening, listQuery, sizeLabel, statusTone, type Opening } from './api';
import { mapOpening } from '../issues/issueSources';

function opening(over: Partial<Opening> = {}): Opening {
  return {
    id: 'o1', project_id: 'p1', number: 'OPN-0001', title: 'Supply duct through core wall', description: '',
    status: 'submitted', requesting_discipline: 'mechanical', host_discipline: 'structural',
    host_model_id: null, host_element_id: null, host_stable_id: 'W-1', host_element_name: 'Core wall',
    host_element_type: null, host_thickness_mm: null, host_fire_rating: null, penetrating_model_id: null,
    penetrating_stable_id: null, penetrating_element_name: null, penetrating_system: 'duct', shape: 'rect',
    width_mm: '400.00', height_mm: '300.00', diameter_mm: null, clearance_mm: '25.00',
    fire_rating_required: null, seal_system: null, sleeve_required: false, firestop_required: false,
    level: 'L02', elevation_m: null, x: null, y: null, z: null, document_id: null, page: null,
    sheet_x: null, sheet_y: null, source_kind: 'manual', source_id: null, clash_issue_id: null,
    clash_resolved_at: null, reviewer_id: 'u2', due_date: '2026-03-10', submitted_at: null, decided_at: null,
    decision_note: null, built_at: null, verified_at: null, inspection_id: null, punch_item_id: null,
    revision: 1, history: [], created_by: null, created_at: '2026-03-01T10:00:00Z', updated_at: '2026-03-01T10:00:00Z',
    allowed_transitions: [], validation_warnings: [],
    ...over,
  };
}

describe('opening helpers', () => {
  it('labels rectangular and round sizes with clearance', () => {
    expect(sizeLabel(opening())).toBe('400 x 300 mm (+25)');
    expect(sizeLabel(opening({ shape: 'round', diameter_mm: '110', clearance_mm: null }))).toBe('Ø110 mm');
  });
  it('is overdue only while a decision is owed', () => {
    const now = new Date('2026-03-12T00:00:00Z');
    expect(isOverdueOpening(opening(), now)).toBe(true);
    expect(isOverdueOpening(opening({ status: 'approved' }), now)).toBe(false);
    expect(isOverdueOpening(opening({ due_date: '2026-03-20' }), now)).toBe(false);
  });
  it('maps statuses to tones and open set', () => {
    expect(statusTone('rejected')).toBe('error');
    expect(statusTone('verified')).toBe('success');
    expect(isOpenOpening('draft')).toBe(true);
    expect(isOpenOpening('verified')).toBe(false);
  });
  it('builds the list query with repeated statuses', () => {
    expect(listQuery('p1', { status: ['approved', 'built'], q: ' duct ' })).toBe(
      'project_id=p1&status=approved&status=built&q=duct&limit=200',
    );
  });
  it('groups the register by level then host', () => {
    const g = groupRegister([
      opening({ id: 'a', level: 'L01' }),
      opening({ id: 'b', level: 'L01', host_element_name: 'Slab' }),
      opening({ id: 'c', level: 'L02' }),
    ]);
    expect(g.map((x) => x.level)).toEqual(['L01', 'L02']);
    expect(g[0]!.hosts.map((h) => h.host)).toEqual(['Core wall', 'Slab']);
  });
});

describe('issues hub opening source', () => {
  it('keeps live requests and drops finished ones', () => {
    const live = mapOpening(opening({ fire_rating_required: 'EI 90' }));
    expect(live).toMatchObject({
      id: 'opening:o1', source: 'opening', status: 'in_progress', priority: 'high',
      assignee: 'u2', dueDate: '2026-03-10', deepLink: '/openings/o1', title: 'OPN-0001 Supply duct through core wall',
    });
    expect(mapOpening(opening({ status: 'approved' }))).toMatchObject({ status: 'resolved', dueDate: null, priority: 'medium' });
    expect(mapOpening(opening({ status: 'verified' }))).toBeNull();
    expect(mapOpening(opening({ status: 'withdrawn' }))).toBeNull();
  });
});
