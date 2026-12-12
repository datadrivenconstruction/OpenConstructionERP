// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import type { Candidate, ProductSpec } from '../api';
import { approvalNeeds, canSubmitApproval, checkFor, countByStatus, formatActual, formatRequired, isExpired, isValidFxRate, moneyFlow, needsFxRate, rateDeltaPct } from '../logic';

function candidate(over: Partial<Candidate> = {}): Candidate {
  return {
    id: 'c1', spec_id: 's1', catalog_item_id: 'i1', item_sku: 'A', item_name: 'Wall A', unit_rate: '54.20',
    currency: 'EUR', compliance: { overall: 'pass', params: [] }, confidence: null, added_by: null,
    decision: 'pending', decision_reason: null, created_at: '2026-12-12T00:00:00Z', ...over,
  };
}

function spec(over: Partial<ProductSpec> = {}): ProductSpec {
  return {
    id: 's1', project_id: 'p1', code: 'W-01', name: 'Wall', classification_ref: null, spec_type: 'performance',
    unit: 'm2', required_params: [], benchmark_unit_rate: '58.00', currency: 'EUR', rate_source: null,
    status: 'candidates', approved_item_id: null, approved_candidate_id: null, approved_unit_rate: null,
    approved_by: null, approved_at: null, override_reason: null, submittal_id: null, notes: null,
    position_ids: [], candidates: [], created_at: '', updated_at: '', ...over,
  };
}

describe('product specs logic', () => {
  it('needs no reason for a compliant first approval', () => {
    expect(approvalNeeds(spec(), candidate())).toBe('none');
    expect(canSubmitApproval('none', '', '')).toBe(true);
  });

  it('needs an override for failing or unknown compliance', () => {
    expect(approvalNeeds(spec(), candidate({ compliance: { overall: 'fail' } }))).toBe('override');
    expect(approvalNeeds(spec(), candidate({ compliance: {} }))).toBe('override');
    expect(canSubmitApproval('override', '  ', '')).toBe(false);
    expect(canSubmitApproval('override', 'Engineer accepted', '')).toBe(true);
  });

  it('needs a change reason to swap an approved or ordered supplier', () => {
    const approved = spec({ status: 'approved', approved_candidate_id: 'c0' });
    expect(approvalNeeds(approved, candidate())).toBe('change');
    expect(approvalNeeds(spec({ status: 'procured', approved_candidate_id: 'c0' }), candidate({ compliance: { overall: 'fail' } }))).toBe(
      'override_and_change',
    );
    expect(canSubmitApproval('override_and_change', 'x', '')).toBe(false);
    expect(canSubmitApproval('override_and_change', 'x', 'y')).toBe(true);
  });

  it('computes the rate delta against the benchmark (worked example W-01)', () => {
    expect(rateDeltaPct('54.20', '58.00')).toBe(-6.6);
    expect(rateDeltaPct('55.80', '58.00')).toBe(-3.8);
    expect(rateDeltaPct(null, '58.00')).toBeNull();
    expect(rateDeltaPct('1', '0')).toBeNull();
  });

  it('formats required and stated values', () => {
    expect(formatRequired({ constraint: 'in', value: ['EI30', 'EI60'] })).toBe('EI30, EI60');
    expect(formatRequired({ constraint: 'between', value: [600, 800] })).toBe('600-800');
    expect(formatRequired({ constraint: 'exists', value: null })).toBe('');
    expect(formatActual({ value: 12.5, unit: 'mm' })).toBe('12.5');
    expect(formatActual(null)).toBe('');
  });

  it('finds the compliance row by parameter name and counts statuses', () => {
    const c = candidate({ compliance: { overall: 'fail', params: [{ name: 'rw', constraint: 'min', value: 47, unit: 'dB', actual: 45, result: 'fail', reason: '' }] } });
    expect(checkFor(c, 'rw')?.result).toBe('fail');
    expect(checkFor(c, 'other')).toBeUndefined();
    expect(countByStatus([spec(), spec({ status: 'approved' })])).toEqual({ placeholder: 0, candidates: 1, approved: 1, procured: 0 });
  });
});

describe('evidence, currency and expiry', () => {
  it('missing evidence asks for an override reason even when every parameter passes', () => {
    expect(approvalNeeds(spec(), candidate({ missing_evidence: ['ce dop'] }))).toBe('override');
  });
  it('a candidate in another currency needs an explicit rate', () => {
    expect(needsFxRate(spec(), candidate({ currency: 'USD' }))).toBe(true);
    expect(needsFxRate(spec(), candidate())).toBe(false);
    expect(needsFxRate(spec(), candidate({ currency: 'USD', unit_rate: null }))).toBe(false);
  });
  it('accepts only a positive rate, comma or dot', () => {
    expect(isValidFxRate('0,92')).toBe(true);
    expect(isValidFxRate('0')).toBe(false);
    expect(isValidFxRate('')).toBe(false);
  });
  it('evidence expires the day after valid_until', () => {
    expect(isExpired('2026-12-11', '2026-12-12')).toBe(true);
    expect(isExpired('2026-12-12', '2026-12-12')).toBe(false);
    expect(isExpired(null, '2026-12-12')).toBe(false);
  });

  it('re-approving the accepted candidate at a new rate needs a change reason', () => {
    const approved = spec({ status: 'approved', approved_candidate_id: 'c1', approved_unit_rate: '50.00' });
    expect(approvalNeeds(approved, candidate({ id: 'c1' }))).toBe('change');
  });

  it('money flow: wall placeholder approved below benchmark releases the difference', () => {
    // 1,240 m2 x 58.00 = 71,920.00 held; candidate at 54.20 commits 67,208.00; 4,712.00 released.
    const f = moneyFlow(spec(), candidate(), '1240', null);
    expect(f).toMatchObject({ held: 71920, committed: 67208, variance: -4712, previous: null, clientSignOff: false });
  });

  it('money flow: a foreign quote waits for the FX rate, then converts', () => {
    expect(moneyFlow(spec(), candidate({ currency: 'USD', unit_rate: '50' }), '1240', null).committed).toBeNull();
    const f = moneyFlow(spec(), candidate({ currency: 'USD', unit_rate: '50' }), '1240', '1.10');
    expect(f.rate).toBeCloseTo(55);
    expect(f.committed).toBe(68200);
  });

  it('money flow: a swap past the threshold or a named product needs the client', () => {
    const approved = spec({ status: 'approved', approved_candidate_id: 'c0', approved_unit_rate: '54.20' });
    const f = moneyFlow(approved, candidate({ unit_rate: '55.80' }), '1240', null, '3');
    expect(f.previous).toBe(67208);
    expect(f.clientSignOff).toBe(false); // +2.95 %
    expect(moneyFlow(approved, candidate({ unit_rate: '60' }), '1240', null, '3').clientSignOff).toBe(true);
    expect(moneyFlow(spec({ spec_type: 'proprietary' }), candidate(), '1', null).clientSignOff).toBe(true);
  });
});
