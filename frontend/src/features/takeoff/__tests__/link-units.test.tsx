import { useState } from 'react';
import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { linkConversion, resolveLinkQuantity } from '../lib/link-units';
import { useTakeoffLinkGuard, type LinkTarget, type Measured } from '../components/useTakeoffLinkGuard';

describe('resolveLinkQuantity', () => {
  // Same table as backend/tests/unit/test_takeoff_link_respects_units.py.
  it.each([
    [586, 'sq ft', 'm2', 54.4412],
    [54.441233, 'm2', 'ft2', 586],
    [54.441233, 'm²', 'sqft', 586],
    [100, 'ft', 'm', 30.48],
    [30.48, 'm', 'ft', 100],
    [30.48, 'm', 'lf', 100],
    [7.5, 'm', 'lm', 7.5],
    [12.345678, 'm2', 'M²', 12.345678],
    [3, 'pcs', 'ea', 3],
  ])('%s %s into %s is %s', (value, from, to, expected) => {
    expect(resolveLinkQuantity(value, from, to)).toEqual({ ok: true, quantity: expected, unit: to, adoptsUnit: false });
  });

  it.each([
    ['m2', 'm', 'dimension'],
    ['pcs', 'm3', 'dimension'],
    ['m2', 'lsum', 'lump_sum'],
    ['pcs', 'Lump sum', 'lump_sum'],
    ['m2', 'set', 'unknown_unit'],
    ['', 'm2', 'unknown_unit'],
  ])('blocks %s into %s (%s)', (from, to, reason) => {
    expect(resolveLinkQuantity(1, from, to)).toMatchObject({ ok: false, reason });
  });

  it('gives a line without a unit the measured one', () => {
    expect(resolveLinkQuantity(5, 'm2', '')).toEqual({ ok: true, quantity: 5, unit: 'm2', adoptsUnit: true });
  });
});

describe('linkConversion', () => {
  it('is shown only when the reader and the position count in different units', () => {
    expect(linkConversion({ value: 586, unit: 'sq ft' }, { quantity: 54.4412, unit: 'm2' })).toEqual({
      from: '586 sq ft',
      to: '54.4412 m2',
    });
    expect(linkConversion({ value: 586, unit: 'sq ft' }, { quantity: 586, unit: 'ft2' })).toBeNull();
    expect(linkConversion({ value: 3, unit: 'm' }, { quantity: 3, unit: 'lm' })).toBeNull();
  });
});

describe('useTakeoffLinkGuard', () => {
  function Harness({ position, measured, shown }: { position: LinkTarget; measured: Measured; shown?: Measured }) {
    const { plan, dialogs } = useTakeoffLinkGuard();
    const [result, setResult] = useState('');
    return (
      <>
        <button onClick={async () => setResult(JSON.stringify(await plan(position, measured, { shown })))}>link</button>
        <output data-testid="result">{result}</output>
        {dialogs}
      </>
    );
  }
  const result = () => screen.getByTestId('result').textContent;

  it('shows the conversion and the factored quantity before writing the net one', async () => {
    render(
      <Harness
        position={{ ordinal: '05.10', unit: 'm2', quantity: 110, net_quantity: '100' }}
        measured={{ value: 54.441233, unit: 'm2' }}
        shown={{ value: 586, unit: 'sq ft' }}
      />,
    );
    fireEvent.click(screen.getByText('link'));
    expect((await screen.findByTestId('link-unit-conversion')).textContent).toContain('586 sq ft');
    expect(screen.getByTestId('link-overwrite-changes').textContent).toContain('59.8854 m2');
    fireEvent.click(screen.getByTestId('confirm-dialog-confirm'));
    await waitFor(() => expect(result()).toContain('"quantity":54.441233'));
  });

  it('asks about a conversion even when the position is still empty', async () => {
    render(<Harness position={{ ordinal: '1', unit: 'ft', quantity: 0 }} measured={{ value: 30.48, unit: 'm' }} />);
    fireEvent.click(screen.getByText('link'));
    expect((await screen.findByTestId('link-unit-conversion')).textContent).toContain('100 ft');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(result()).toBe('{"status":"cancelled"}'));
  });

  it('links without a question when nothing changes', async () => {
    render(<Harness position={{ ordinal: '1', unit: 'm', quantity: 0 }} measured={{ value: 5, unit: 'm' }} />);
    fireEvent.click(screen.getByText('link'));
    await waitFor(() => expect(result()).toContain('"status":"ok"'));
  });

  it.each([
    ['Create a new position', 'create'],
    ['Choose another position', 'cancelled'],
  ])('blocks area into length and offers both ways on (%s)', async (button, status) => {
    render(<Harness position={{ ordinal: '05.10', unit: 'm', quantity: 7 }} measured={{ value: 586, unit: 'm2' }} />);
    fireEvent.click(screen.getByText('link'));
    expect((await screen.findByTestId('link-unit-blocked')).textContent).toContain('05.10');
    fireEvent.click(screen.getByRole('button', { name: button }));
    await waitFor(() => expect(result()).toBe(`{"status":"${status}"}`));
  });
});
