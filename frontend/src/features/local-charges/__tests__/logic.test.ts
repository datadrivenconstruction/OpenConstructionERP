// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { BASES, type ChargeLine, type Rule } from '../api';
import { basesToAsk, canClaimExemption, emptyForm, exactDecimal, formFromRule, toContent, trimDecimal } from '../logic';

const filled = { ...emptyForm('EUR'), valid_from: '2026-01-01' };

describe('exactDecimal', () => {
  it('keeps every digit and never goes through a float', () => {
    expect(exactDecimal('12345678901234.1234')).toBe('12345678901234.1234');
    expect(exactDecimal('15,000,000')).toBe('15000000');
    expect(exactDecimal('0,5')).toBe('0.5');
  });
  it('tells an empty field from one that is not a number', () => {
    expect(exactDecimal(' ')).toBeNull();
    expect(exactDecimal('5 %')).toBeUndefined();
    expect(exactDecimal('-5')).toBeUndefined();
  });
});

describe('toContent', () => {
  it('sends only the figures of the chosen method', () => {
    const { content, invalid } = toContent({ ...filled, method: 'fixed', fixed_amount: '340', rate_pct: 'x', minimum: '5' });
    expect(invalid.size).toBe(0);
    expect(content).toMatchObject({ fixed_amount: '340', rate_pct: null, brackets: [], minimum: null });
  });
  it('keeps the open top bracket', () => {
    const brackets = [{ up_to: '15000000', rate_pct: '5' }, { up_to: '', rate_pct: '7' }];
    const { content } = toContent({ ...filled, method: 'marginal', brackets });
    expect(content.brackets).toEqual([{ up_to: '15000000', rate_pct: '5' }, { up_to: null, rate_pct: '7' }]);
  });
  it('keeps typed brackets while the method is not known, but no empty rows', () => {
    const brackets = [{ up_to: '1000', rate_pct: '2' }, { up_to: '', rate_pct: '3' }, { up_to: '', rate_pct: '' }];
    const { content } = toContent({ ...filled, brackets });
    expect(content.method).toBeNull();
    expect(content.brackets).toEqual([{ up_to: '1000', rate_pct: '2' }, { up_to: null, rate_pct: '3' }]);
    expect(toContent(filled).content.brackets).toEqual([]);
    expect(toContent({ ...filled, brackets: [{ up_to: 'x', rate_pct: '' }] }).invalid.has('up_to_0')).toBe(true);
  });
  it('lets an unfinished rule through but not a wrong entry', () => {
    expect(toContent(filled).invalid.size).toBe(0);
    const wrong = toContent({ ...filled, currency: 'E', valid_until: '2025-01-01', source_url: 'ordinance.pdf', minimum: '9', maximum: '5' });
    expect([...wrong.invalid].sort()).toEqual(['currency', 'maximum', 'source_url', 'valid_until']);
    expect(toContent(emptyForm('EUR')).invalid.has('valid_from')).toBe(true);
  });
});

describe('formFromRule', () => {
  it('round-trips a stored version', () => {
    const content = toContent({ ...filled, method: 'flat', rate_pct: '1.25', exemptions: 'Public housing\nSchools' }).content;
    const stored = { ...content, rate_pct: '1.250000' } as Rule;
    expect(toContent(formFromRule(stored)).content).toEqual(content);
  });
  it('drops only the padding zeros', () => {
    expect(trimDecimal('100.0000')).toBe('100');
    expect(trimDecimal('100')).toBe('100');
    expect(trimDecimal('0.0500')).toBe('0.05');
  });
});

describe('canClaimExemption', () => {
  it('only where the claim would change the result', () => {
    const line = (status: string, reviewed?: boolean) => ({ status, reviewed }) as ChargeLine;
    expect(canClaimExemption(line('reviewed', true))).toBe(true);
    expect(canClaimExemption(line('exempt', true))).toBe(true);
    expect(canClaimExemption(line('base_missing', true))).toBe(true);
    expect(canClaimExemption(line('currency', true))).toBe(false);
    expect(canClaimExemption(line('provisional', false))).toBe(false);
  });
});

describe('basesToAsk', () => {
  it('asks for the bases in use in a fixed order, or for the construction cost', () => {
    expect(basesToAsk(['taxable_sales', 'gross_receipts'], BASES)).toEqual(['gross_receipts', 'taxable_sales']);
    expect(basesToAsk([], BASES)).toEqual(['construction_cost']);
  });
});
