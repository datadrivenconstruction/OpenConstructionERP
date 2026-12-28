import { useState } from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { OfferScheduleEditor } from './OfferScheduleEditor';
import { rowsFromTemplate, type ScheduleRow } from './schedule';

function Harness({ initial, readOnly = false }: { initial: ScheduleRow[]; readOnly?: boolean }) {
  const [rows, setRows] = useState(initial);
  return <OfferScheduleEditor rows={rows} net="48350.00" currency="EUR" readOnly={readOnly} onChange={setRows} />;
}

describe('OfferScheduleEditor', () => {
  it('shows a green status for a complete schedule and announces it politely', () => {
    render(<Harness initial={rowsFromTemplate('30_40_30', '48350.00', 'EUR')} />);
    const bar = screen.getByRole('status');
    expect(bar.getAttribute('aria-live')).toBe('polite');
    expect(bar.getAttribute('data-state')).toBe('ok');
  });

  it('recomputes the amount on blur and lets the last row take the rest', () => {
    render(<Harness initial={rowsFromTemplate('30_40_30', '48350.00', 'EUR')} />);
    const percents = screen.getAllByLabelText('%');
    const first = percents[0] as HTMLElement;
    fireEvent.change(first, { target: { value: '50' } });
    fireEvent.blur(first);
    const amounts = screen.getAllByRole('textbox').filter((el) => (el as HTMLInputElement).value === '24175.00');
    expect(amounts.length).toBe(1);
    expect(screen.getByRole('status').getAttribute('data-state')).toBe('ok');
  });

  it('offers the 30 / 40 / 30 start when the schedule is empty and hides it when read-only', () => {
    const { unmount } = render(<Harness initial={[]} />);
    expect(screen.getByRole('button')).toBeTruthy();
    unmount();
    render(<Harness initial={[]} readOnly />);
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('saves a typed field once, when it is left', () => {
    const onChange = vi.fn();
    render(<OfferScheduleEditor rows={rowsFromTemplate('30_40_30', '48350.00', 'EUR')} net="48350.00" currency="EUR" onChange={onChange} />);
    const name = screen.getAllByLabelText('Instalment')[0] as HTMLInputElement;
    for (const value of ['R', 'Ro', 'Roof']) fireEvent.change(name, { target: { value } });
    expect(name.value).toBe('Roof');
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.blur(name);
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange.mock.calls[0]?.[0][0].name).toBe('Roof');
  });

  it('keeps a chosen amount and lets the last instalment take the rest', () => {
    render(<Harness initial={rowsFromTemplate('50_50', '48350.00', 'EUR')} />);
    fireEvent.change(screen.getByLabelText('Percent or amount', { selector: 'select' }), { target: { value: 'value' } });
    const amounts = () => screen.getAllByLabelText('Amount (net)') as HTMLInputElement[];
    fireEvent.change(amounts()[0] as HTMLElement, { target: { value: '5000,5' } });
    fireEvent.blur(amounts()[0] as HTMLElement);
    expect(amounts().map((el) => el.value)).toEqual(['5000.5', '43349.50']);
  });

  it('saves the schedule as a company template, amounts with their currency', async () => {
    const onSaveTemplate = vi.fn().mockResolvedValue(true);
    const rows = rowsFromTemplate('50_50', '48350.00', 'EUR');
    rows[0] = { ...rows[0]!, basis: 'value' };
    render(<OfferScheduleEditor rows={rows} net="48350.00" currency="EUR" onChange={vi.fn()} onSaveTemplate={onSaveTemplate} />);
    fireEvent.click(screen.getByRole('button', { name: 'Save as template' }));
    fireEvent.change(screen.getByLabelText('Template name'), { target: { value: 'Half' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await vi.waitFor(() => expect(screen.queryByLabelText('Template name')).toBeNull());
    expect(onSaveTemplate.mock.calls[0]?.[0]).toMatchObject({ name: 'Half', currency: 'EUR', rows: [{ basis: 'value', value: '24175.00' }, { basis: 'percent' }] });
  });
});
