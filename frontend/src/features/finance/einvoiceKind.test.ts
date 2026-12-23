import { describe, expect, it } from 'vitest';
import {
  EMPTY_KIND_FORM,
  KIND_CODE,
  earlierInvoices,
  kindFromCode,
  metadataWithKind,
  readKindForm,
} from './einvoiceKind';

const inv = (id: string, number: string, over: Record<string, unknown> = {}) => ({
  id,
  invoice_number: number,
  invoice_date: '2027-01-10',
  amount_total: '595.00',
  contact_id: 'c1',
  status: 'approved',
  metadata: { einvoice: { type_code: '875' } },
  ...over,
});

describe('earlier invoices a final invoice can deduct', () => {
  const all = [
    inv('a', 'AR-1'),
    inv('b', 'AR-2', { invoice_date: '2027-01-20', amount_total: '357.00' }),
    inv('c', 'GS-1', { metadata: { einvoice: { type_code: '381' } } }),
    inv('d', 'SR-0', { metadata: { einvoice: { type_code: '876' } } }),
    inv('e', 'AR-X', { contact_id: 'other' }),
    inv('f', 'AR-V', { status: 'cancelled' }),
    inv('g', 'SELF'),
  ];

  it('keeps the same customer, drops credit notes, final invoices, cancelled ones and itself', () => {
    const numbers = earlierInvoices(all, 'g', 'c1').map((e) => e.number);
    expect(numbers).toEqual(['AR-1', 'AR-2']);
  });

  it('carries the gross amount as the server wrote it', () => {
    expect(earlierInvoices(all, 'g', 'c1').map((e) => e.gross)).toEqual(['595.00', '357.00']);
  });

  it('offers nothing before a customer is chosen', () => {
    expect(earlierInvoices(all, null, '')).toEqual([]);
  });
});

describe('writing the kind into metadata.einvoice', () => {
  const candidates = [
    { number: 'AR-1', date: '2027-01-10', gross: '595.00' },
    { number: 'AR-2', date: '2027-01-20', gross: '357.00' },
  ];

  it('stores the BT-3 code and the period for a partial invoice', () => {
    const meta = metadataWithKind(
      { other: 1, einvoice: { buyer_reference: 'x' } },
      { ...EMPTY_KIND_FORM, einvoice_kind: 'partial', period_start: '2027-01-01', period_end: '2027-01-31' },
      candidates,
    );
    expect(meta).toEqual({
      other: 1,
      einvoice: { buyer_reference: 'x', type_code: '875', period_start: '2027-01-01', period_end: '2027-01-31' },
    });
  });

  it('a final invoice deducts every earlier invoice until the user unticks one', () => {
    const all = metadataWithKind({}, { ...EMPTY_KIND_FORM, einvoice_kind: 'final' }, candidates);
    expect((all.einvoice as { preceding_invoices: unknown[] }).preceding_invoices).toEqual([
      { number: 'AR-1', date: '2027-01-10', deducted_amount: '595.00' },
      { number: 'AR-2', date: '2027-01-20', deducted_amount: '357.00' },
    ]);
    const one = metadataWithKind(
      {},
      { ...EMPTY_KIND_FORM, einvoice_kind: 'final', preceding_numbers: ['AR-2'] },
      candidates,
    );
    expect((one.einvoice as { preceding_invoices: { number: string }[] }).preceding_invoices.map((p) => p.number)).toEqual([
      'AR-2',
    ]);
  });

  it('a normal invoice drops a stale code and deductions and keeps the rest', () => {
    const meta = metadataWithKind(
      { einvoice: { buyer_reference: 'x', type_code: '876', preceding_invoices: [{ number: 'A' }] } },
      EMPTY_KIND_FORM,
      candidates,
    );
    expect(meta).toEqual({ einvoice: { buyer_reference: 'x' } });
  });

  it('reads back what it wrote', () => {
    const meta = metadataWithKind(
      {},
      { ...EMPTY_KIND_FORM, einvoice_kind: 'final', period_start: '2027-01-01', preceding_numbers: ['AR-1'] },
      candidates,
    );
    expect(readKindForm(meta)).toEqual({
      einvoice_kind: 'final',
      period_start: '2027-01-01',
      period_end: '',
      preceding_numbers: ['AR-1'],
    });
  });

  it('maps 326 and 875 to a partial invoice', () => {
    expect(kindFromCode('326')).toBe('partial');
    expect(kindFromCode('875')).toBe('partial');
    expect(kindFromCode('')).toBe('invoice');
  });
});

describe('final invoice type code (UNTDID 1001)', () => {
  it('writes 877 (final construction invoice), not 876 (partial final)', () => {
    expect(KIND_CODE.final).toBe('877');
    const meta = metadataWithKind({}, { ...EMPTY_KIND_FORM, einvoice_kind: 'final', preceding_numbers: [] }, []);
    expect((meta.einvoice as { type_code: string }).type_code).toBe('877');
  });

  it('still reads an invoice stored with 876 as final', () => {
    expect(kindFromCode('876')).toBe('final');
    expect(kindFromCode('877')).toBe('final');
  });

  it('keeps the stored code of an issued invoice and corrects a draft', () => {
    const stored = { einvoice: { type_code: '876' } };
    const form = { ...EMPTY_KIND_FORM, einvoice_kind: 'final' as const, preceding_numbers: [] };
    const code = (issued: boolean) =>
      (metadataWithKind(stored, form, [], issued).einvoice as { type_code: string }).type_code;
    expect(code(true)).toBe('876');
    expect(code(false)).toBe('877');
  });
});
