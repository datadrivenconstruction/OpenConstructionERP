// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Quantity factor in the grid: priced quantity = net quantity x factor, factor
 * resolved position > section > bill > 1, columns hidden until a factor other
 * than 1 exists, and a bulk "Set quantity factor" on the selection.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, cleanup, screen, fireEvent } from '@testing-library/react';
import type { ColDef } from 'ag-grid-community';

import { getColumnDefs, type BOQColumnContext } from './columnDefs';
import { BOQ_HIDDEN_BY_DEFAULT, BOQ_PICKER_COLUMNS } from './columnPrefs';
import {
  effectiveQuantityFactor,
  hasActiveQuantityFactor,
  parseFactorInput,
  type FactorRow,
} from './quantityFactor';
import { BatchActionBar } from '../BatchActionBar';
import { useAuthStore } from '@/stores/useAuthStore';

const rows: FactorRow[] = [
  { id: 'sec', parent_id: null, quantity_factor: '1.2' },
  { id: 'a', parent_id: 'sec', net_quantity: '10' },
  { id: 'b', parent_id: null, net_quantity: '10' },
  { id: 'c', parent_id: 'sec', net_quantity: '10', quantity_factor: '1.05' },
];
const byId = new Map(rows.map((r) => [r.id, r]));

describe('effectiveQuantityFactor', () => {
  it('resolves position > section > bill > 1 with its source', () => {
    expect(effectiveQuantityFactor(byId.get('c')!, byId, '1.1')).toEqual({ factor: '1.05', source: 'position' });
    expect(effectiveQuantityFactor(byId.get('a')!, byId, '1.1')).toEqual({ factor: '1.2', source: 'section' });
    expect(effectiveQuantityFactor(byId.get('b')!, byId, '1.1')).toEqual({ factor: '1.1', source: 'boq' });
    expect(effectiveQuantityFactor(byId.get('b')!, byId, null)).toEqual({ factor: '1', source: 'default' });
  });
});

describe('hasActiveQuantityFactor', () => {
  it('is false for a bill without factors and true once one differs from 1', () => {
    expect(hasActiveQuantityFactor([{ id: 'x', quantity_factor: null }], null)).toBe(false);
    expect(hasActiveQuantityFactor([{ id: 'x', net_quantity: '5', quantity_factor: '1' }], null)).toBe(false);
    expect(hasActiveQuantityFactor(rows, null)).toBe(true);
    expect(hasActiveQuantityFactor([{ id: 'x', net_quantity: '5' }], '1.1')).toBe(true);
  });
});

describe('parseFactorInput', () => {
  it('accepts (0, 10], clears on empty, rejects the rest', () => {
    expect(parseFactorInput('1,05')).toBe('1.05');
    expect(parseFactorInput('10')).toBe('10');
    expect(parseFactorInput('')).toBeNull();
    expect(parseFactorInput('0')).toBeUndefined();
    expect(parseFactorInput('10.5')).toBeUndefined();
    expect(parseFactorInput('abc')).toBeUndefined();
  });
});

describe('grid columns', () => {
  const ctx = (extra: Partial<BOQColumnContext> = {}): BOQColumnContext => ({
    currencySymbol: '€',
    currencyCode: 'EUR',
    locale: 'en-US',
    fmt: new Intl.NumberFormat('en-US'),
    t: (key: string, opts?: Record<string, string>) =>
      ((opts?.defaultValue as string) ?? key).replace(/\{\{(\w+)\}\}/g, (_m, k: string) => opts?.[k] ?? ''),
    ...extra,
  });
  const col = (defs: ColDef[], field: string) => {
    const c = defs.find((d) => d.field === field);
    if (!c) throw new Error(`${field} column missing`);
    return c;
  };

  it('puts Net qty and Factor before Qty, hidden by default', () => {
    const defs = getColumnDefs(ctx());
    const fields = defs.map((d) => d.field);
    expect(fields.indexOf('net_quantity')).toBe(fields.indexOf('quantity') - 2);
    expect(fields.indexOf('quantity_factor')).toBe(fields.indexOf('quantity') - 1);
    expect(col(defs, 'net_quantity').hide).toBe(true);
    expect(col(defs, 'quantity_factor').hide).toBe(true);
    expect(BOQ_PICKER_COLUMNS.map((c) => c.id)).toEqual(expect.arrayContaining(['net_quantity', 'quantity_factor']));
    expect(BOQ_HIDDEN_BY_DEFAULT.has('quantity_factor')).toBe(true);
  });

  it('shows both columns when a factor is active and explains an inherited factor', () => {
    const of = (row: Record<string, unknown>) => effectiveQuantityFactor(row as unknown as FactorRow, byId, null);
    const defs = getColumnDefs(ctx({ showQuantityFactor: true, quantityFactorOf: of }));
    const factor = col(defs, 'quantity_factor');
    expect(factor.hide).toBe(false);
    const data = byId.get('a') as unknown as Record<string, unknown>;
    const fmt = factor.valueFormatter as (p: unknown) => string;
    expect(fmt({ value: null, data })).toBe('1.2');
    const tip = factor.tooltipValueGetter as (p: unknown) => string;
    expect(tip({ data })).toContain('inherited from the section');
    const parse = factor.valueParser as (p: unknown) => unknown;
    expect(parse({ newValue: '1,1', oldValue: null })).toBe('1.1');
    expect(parse({ newValue: '11', oldValue: '1.05' })).toBe('1.05');
  });
});

describe('bulk set quantity factor', () => {
  afterEach(() => {
    cleanup();
    useAuthStore.setState({ userRole: null });
  });

  it('sends the factor and the reason for the selection', () => {
    useAuthStore.setState({ userRole: 'editor' });
    const onBatchFactor = vi.fn();
    render(
      <BatchActionBar
        selectedIds={['p1', 'p2']}
        onBatchDelete={vi.fn()}
        onBatchChangeUnit={vi.fn()}
        onClearSelection={vi.fn()}
        onBatchFactor={onBatchFactor}
      />,
    );
    fireEvent.click(screen.getByTestId('batch-set-qty-factor'));
    fireEvent.change(screen.getByLabelText('Factor (> 0)'), { target: { value: '1.08' } });
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'laps' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(onBatchFactor).toHaveBeenCalledWith(['p1', 'p2'], 'set_factor', 1.08, 'laps');
  });

  it('refuses a factor above 10', () => {
    useAuthStore.setState({ userRole: 'editor' });
    const onBatchFactor = vi.fn();
    render(
      <BatchActionBar
        selectedIds={['p1']}
        onBatchDelete={vi.fn()}
        onBatchChangeUnit={vi.fn()}
        onClearSelection={vi.fn()}
        onBatchFactor={onBatchFactor}
      />,
    );
    fireEvent.click(screen.getByTestId('batch-set-qty-factor'));
    fireEvent.change(screen.getByLabelText('Factor (> 0)'), { target: { value: '12' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(onBatchFactor).not.toHaveBeenCalled();
  });
});
