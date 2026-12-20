// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Two report shapes the page used to misread. A report in which nothing was
// checked carries a null score, and the page turned it into 0 %, red, as if
// every check had failed. A rule that crashed comes back as a failing INFO row
// flagged is_engine_error, which the server leaves out of every count; the page
// listed it as an Info finding anyway, so the filter counts disagreed with the
// header and a crash read like a data problem.
import { describe, it, expect } from 'vitest';
import { mapRunResponse, mapStoredReport, type RunValidationResponse } from './ValidationPage';

const crashed = {
  rule_id: 'boq_quality.unit_rate_in_range',
  rule_name: 'Unit rate in range',
  severity: 'info',
  status: 'info',
  passed: false,
  message: 'Rule execution failed: boq_quality.unit_rate_in_range',
  element_ref: null,
  details: { error: 'internal_error' },
  suggestion: null,
  is_engine_error: true,
};

const realInfo = {
  rule_id: 'boq_quality.section_without_items',
  rule_name: 'Section without items',
  severity: 'info',
  status: 'info',
  passed: false,
  message: 'Section 02 has no items',
  element_ref: 'sec-2',
  details: {},
  suggestion: null,
  is_engine_error: false,
};

function runResponse(overrides: Partial<RunValidationResponse>): RunValidationResponse {
  return {
    report_id: 'r-1',
    status: 'info',
    score: 0.9,
    total_rules: 2,
    passed_count: 0,
    warning_count: 0,
    error_count: 0,
    info_count: 1,
    rule_sets: ['boq_quality'],
    duration_ms: 3,
    results: [crashed, realInfo],
    ...overrides,
  };
}

function storedReport(score: string | null, results: unknown[]) {
  return {
    id: 'r-2',
    project_id: 'p-1',
    target_type: 'boq',
    target_id: 'b-1',
    rule_set: 'boq_quality',
    status: 'info',
    score,
    total_rules: results.length,
    passed_count: 0,
    error_count: 0,
    warning_count: 0,
    results: results as never[],
    created_at: '2026-12-20T09:00:00Z',
    metadata: { rule_sets: ['boq_quality'] },
  };
}

describe('validation report without a quality signal', () => {
  it('keeps a null score null on a live run', () => {
    const report = mapRunResponse(runResponse({ status: 'unsupported', score: null, results: [] }));
    expect(report.score).toBeNull();
  });

  it('keeps a null score null on a stored report', () => {
    expect(mapStoredReport(storedReport(null, [])).score).toBeNull();
  });

  it('still reads a stored score', () => {
    expect(mapStoredReport(storedReport('0.25', [])).score).toBe(0.25);
  });
});

describe('rules that crashed', () => {
  it('are not listed as findings of a live run, only counted', () => {
    const report = mapRunResponse(runResponse({}));
    expect(report.results.map((r) => r.rule_id)).toEqual(['boq_quality.section_without_items']);
    expect(report.engine_errors).toBe(1);
  });

  it('are not listed as findings of a stored report, only counted', () => {
    const report = mapStoredReport(storedReport('0.9', [crashed, realInfo]));
    expect(report.results.map((r) => r.rule_id)).toEqual(['boq_quality.section_without_items']);
    expect(report.counts.infos).toBe(1);
    expect(report.engine_errors).toBe(1);
  });
});
