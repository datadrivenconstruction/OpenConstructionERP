import { fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReactElement } from 'react';
import type { Offer } from './api';
import { DraftChanges, OfferMarkups, OfferTaxes, OutdatedDownload, ReloadTexts } from './OfferDraftChanges';
import { schedulesComplete, templatesForSave } from './ScheduleTemplatesCard';
import type { ScheduleRow } from './schedule';

const apiPost = vi.hoisted(() => vi.fn());
vi.mock('@/shared/lib/api', async (original) => ({ ...(await original<typeof import('@/shared/lib/api')>()), apiPost }));

const GST_QST = [
  { code: 'gst', label: 'GST', rate: '5' },
  { code: 'qst', label: 'QST', rate: '9.975' },
];
const offer = (over: Partial<Offer> = {}) =>
  ({
    id: 'o1', locale: 'fr-CA', tax_mode: 'standard', tax_label: 'MwSt.', tax_rate: '19', tax_components: [],
    boq_changed: false, tax_changed: false, project_taxes: [], market_taxes: [], ...over,
  }) as unknown as Offer;
const show = (ui: ReactElement) => render(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>);

beforeEach(() => {
  apiPost.mockReset();
  apiPost.mockResolvedValue({
    id: 'o1',
    current: { net: '100', tax_total: '19', gross: '119' },
    changed: { net: '200', tax_total: '29.95', gross: '229.95' },
  });
});
const apply = async () => fireEvent.click(await screen.findByRole('button', { name: 'Apply change' }));

describe('a draft that fell behind its project', () => {
  it('says nothing while nothing changed', () => {
    show(<DraftChanges offer={offer()} />);
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('names both taxes and takes the project tax over on request', async () => {
    show(<DraftChanges offer={offer({ tax_changed: true, project_taxes: GST_QST })} />);
    const notice = screen.getByTestId('offer-tax-changed');
    expect(notice.textContent).toContain('GST 5% + QST 9.975%');
    expect(notice.textContent).toContain('MwSt. 19%');
    fireEvent.click(screen.getAllByRole('button')[0] as HTMLElement);
    await apply();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/v1/offers/o1/refresh', { taxes: 'apply' }));
  });

  it('shows the new totals first and updates the prices once they are confirmed', async () => {
    show(<DraftChanges offer={offer({ boq_changed: true })} />);
    fireEvent.click(screen.getByRole('button'));
    expect(await screen.findByText(/119.*229/)).toBeTruthy();
    expect(apiPost).toHaveBeenCalledTimes(1);
    expect(apiPost).toHaveBeenCalledWith('/v1/offers/o1/change-preview', {});
    await apply();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/v1/offers/o1/refresh', { boq: true }));
  });

  it('reloads the default texts only after a confirmation', async () => {
    show(<ReloadTexts offer={offer()} />);
    fireEvent.click(screen.getByRole('button'));
    expect(apiPost).not.toHaveBeenCalled();
    const buttons = screen.getAllByRole('button', { name: /reload/i });
    fireEvent.click(buttons[buttons.length - 1] as HTMLElement);
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/v1/offers/o1/texts/reload', {}));
  });
});

it('asks before an outdated draft is downloaded', () => {
  const onConfirm = vi.fn();
  render(<OutdatedDownload open onCancel={vi.fn()} onConfirm={onConfirm} />);
  expect(screen.getByText(/old figures/)).toBeTruthy();
  expect(onConfirm).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Download draft' }));
  expect(onConfirm).toHaveBeenCalledTimes(1);
});

describe('the tax of a draft', () => {
  it('saves a new rate as one tax and offers no second one in a one-rate market', async () => {
    const onSave = vi.fn();
    show(<OfferTaxes offer={offer()} readOnly={false} onSave={onSave} />);
    const rate = screen.getByDisplayValue('19');
    fireEvent.change(rate, { target: { value: '7' } });
    fireEvent.blur(rate);
    expect(onSave).not.toHaveBeenCalled();
    await apply();
    expect(onSave).toHaveBeenCalledWith({ tax_components: [{ code: '', label: 'MwSt.', rate: '7' }] });
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('puts the saved rate back when the new totals are refused', async () => {
    const onSave = vi.fn();
    show(<OfferTaxes offer={offer()} readOnly={false} onSave={onSave} />);
    fireEvent.change(screen.getByDisplayValue('19'), { target: { value: '7' } });
    fireEvent.blur(screen.getByDisplayValue('7'));
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
    expect(screen.getByDisplayValue('19')).toBeTruthy();
    expect(onSave).not.toHaveBeenCalled();
  });

  it('is locked once the offer is sent and hidden under reverse charge', () => {
    const { unmount } = show(<OfferTaxes offer={offer()} readOnly onSave={vi.fn()} />);
    expect((screen.getByDisplayValue('19') as HTMLInputElement).disabled).toBe(true);
    unmount();
    show(<OfferTaxes offer={offer({ tax_mode: 'reverse_charge' } as Partial<Offer>)} readOnly={false} onSave={vi.fn()} />);
    expect(screen.queryByTestId('sales-taxes')).toBeNull();
  });
});

describe('the markup presentation of a draft behind its estimate', () => {
  it('shows the new totals before it saves', async () => {
    const onSave = vi.fn();
    show(<OfferMarkups offer={offer({ boq_changed: true, markup_presentation: 'spread' })} readOnly={false} onSave={onSave} />);
    const other = screen.getByTestId('offer-spread-markups');
    fireEvent.click(other);
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledTimes(1));
    expect(onSave).not.toHaveBeenCalled();
    await apply();
    expect(onSave).toHaveBeenCalledTimes(1);
  });
});

describe('company payment schedule templates', () => {
  const row = (percent: string, names: Record<string, string>): ScheduleRow =>
    ({ code: '', name: '', kind: 'progress', percent, value: '0', due: { type: 'signing' }, lag_days: 0, names }) as ScheduleRow;

  it('are complete at 100 % with a name of their own and described rows', () => {
    const rows = [row('30', { en: 'Deposit' }), row('70', { fr: 'Solde', en: 'Balance' })];
    expect(schedulesComplete([{ name: 'A', rows }])).toBe(true);
    expect(schedulesComplete([{ name: 'A', rows }, { name: 'a ', rows }])).toBe(false);
    expect(schedulesComplete([{ name: 'A', rows: [row('30', { en: 'Deposit' })] }])).toBe(false);
    expect(schedulesComplete([{ name: 'A', rows: [row('100', {})] }])).toBe(false);
  });

  it('are saved numbered, from the deposit to the final payment', () => {
    const [saved] = templatesForSave([{ name: ' A ', rows: [row('30', { en: 'Deposit' }), row('30,5', { en: 'Roof' }), row('39.5', { en: 'Balance' })] }]);
    expect(saved?.name).toBe('A');
    expect(saved?.rows.map((r) => [r.code, r.kind, r.percent, r.name])).toEqual([
      ['1', 'deposit', '30', 'Deposit'], ['2', 'progress', '30.5', 'Roof'], ['3', 'final', '39.5', 'Balance'],
    ]);
  });

  it('may hold fixed amounts in one currency, with the last instalment taking the rest', () => {
    const rows = [{ ...row('0', { en: 'Deposit' }), value: '5000,50', basis: 'value' as const }, row('0', { en: 'Balance' })];
    expect(schedulesComplete([{ name: 'A', rows }])).toBe(false);
    expect(schedulesComplete([{ name: 'A', currency: 'CAD', rows }])).toBe(true);
    const [saved] = templatesForSave([{ name: 'A', currency: 'CAD', rows }]);
    expect(saved?.currency).toBe('CAD');
    expect(saved?.rows.map((r) => [r.basis, r.percent, r.value])).toEqual([['value', '0', '5000.50'], ['percent', '0', '0']]);
  });
});
