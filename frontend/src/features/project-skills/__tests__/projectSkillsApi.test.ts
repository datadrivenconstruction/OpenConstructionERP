// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';

import { documentFix, type AgentDraft } from '@/features/ai-agents/catalogueApi';
import { parseRule, ruleToText, tryPassed } from '../api';

const draft = (draft_kind: string, payload: Record<string, unknown>) => ({ draft_kind, payload }) as unknown as AgentDraft;

describe('project skills helpers', () => {
  it('accepts only a JSON object as a rule', () => {
    expect(parseRule('{"separator":"-"}')).toEqual({ separator: '-' });
    expect(parseRule('')).toEqual({});
    expect(parseRule('[1]')).toBeNull();
    expect(parseRule('{bad')).toBeNull();
  });

  it('puts internal rule fields last in the editor', () => {
    const text = ruleToText({ _status: 'to_verify', fields: [] });
    expect(text.indexOf('fields')).toBeLessThan(text.indexOf('_status'));
  });

  it('reads pass or fail from either check shape', () => {
    expect(tryPassed({ kind: 'sheet_set', complete: false, ok: undefined })).toBe(false);
    expect(tryPassed({ kind: 'naming', ok: true })).toBe(true);
    expect(tryPassed({ kind: 'custom' })).toBe(true);
  });

  it('shows the fix a document-controller draft applies', () => {
    expect(documentFix(draft('doc_rename', { container_code: 'a_b', suggestion: 'A-B' }))).toEqual({ from: 'a_b', to: 'A-B' });
    expect(documentFix(draft('doc_suitability', { code: 'S2', suggestion: null }))).toEqual({ from: 'S2', to: null });
    expect(documentFix(draft('missing_sheets', { missing: ['A-102'] }))).toBeNull();
    expect(documentFix(draft('rfi', {}))).toBeNull();
  });
});
