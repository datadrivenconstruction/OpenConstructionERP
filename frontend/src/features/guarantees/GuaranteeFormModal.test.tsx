// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// <GuaranteeFormModal />: currency and defaults follow the project's country, a decimal comma
// is accepted as typed, and nothing is sent until reference, amount and currency are valid.

import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('react-i18next', async () => (await import('./testSupport')).i18nMock(vi));
vi.mock('@/shared/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/shared/lib/api')>();
  return { ...actual, apiGet: vi.fn() };
});

import { apiGet } from '@/shared/lib/api';
import { GuaranteeFormModal } from './GuaranteeFormModal';

function open(project: { currency: string; country_code: string }, onSubmit = vi.fn()) {
  vi.mocked(apiGet).mockImplementation(async (url: string) => {
    if (url.includes('/defaults')) return { country: project.country_code, origin: 'FIDIC 2017', types: {} } as never;
    if (url.includes('/facilities')) return { items: [] } as never;
    return project as never;
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <GuaranteeFormModal projectId="p-1" isPending={false} onClose={vi.fn()} onSubmit={onSubmit} />
    </QueryClientProvider>,
  );
  return onSubmit;
}

const submitButton = () => screen.getByRole('button', { name: 'Create guarantee' }) as HTMLButtonElement;

describe('GuaranteeFormModal', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it.each([
    ['JPY', 'JP'],
    ['AED', 'AE'],
  ])('takes the %s currency and the %s defaults from the project', async (currency, country) => {
    open({ currency, country_code: country });
    await waitFor(() => expect((screen.getByLabelText(/Currency/) as HTMLInputElement).value).toBe(currency));
    await waitFor(() =>
      expect(vi.mocked(apiGet).mock.calls.some(([url]) => String(url).includes(`/defaults?country=${country}`))).toBe(true),
    );
  });

  it('stays disabled until reference, amount and a three-letter currency are valid', async () => {
    open({ currency: 'EUR', country_code: 'DE' });
    await waitFor(() => expect((screen.getByLabelText(/Currency/) as HTMLInputElement).value).toBe('EUR'));
    expect(submitButton().disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/Reference/), { target: { value: 'PB-1' } });
    fireEvent.change(screen.getByLabelText(/^Amount/), { target: { value: 'abc' } });
    expect(submitButton().disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/^Amount/), { target: { value: '100' } });
    expect(submitButton().disabled).toBe(false);
    fireEvent.change(screen.getByLabelText(/Currency/), { target: { value: 'EU' } });
    expect(submitButton().disabled).toBe(true);
  });

  it('asks for the cover per kind on a combined bond only and sends an empty one as not stated', async () => {
    const onSubmit = open({ currency: 'EUR', country_code: 'DE' });
    await waitFor(() => expect((screen.getByLabelText(/Currency/) as HTMLInputElement).value).toBe('EUR'));
    expect(screen.queryByLabelText(/Covered for payment/)).toBeNull();
    fireEvent.change(screen.getByLabelText(/^Type/), { target: { value: 'payment_performance_bond' } });
    fireEvent.change(screen.getByLabelText(/Reference/), { target: { value: 'PPB-1' } });
    fireEvent.change(screen.getByLabelText(/^Amount/), { target: { value: '100' } });
    fireEvent.change(screen.getByLabelText(/Covered for payment/), { target: { value: 'x' } });
    expect(submitButton().disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/Covered for payment/), { target: { value: '40' } });
    fireEvent.click(submitButton());
    const body = onSubmit.mock.calls[0]![0] as Record<string, unknown>;
    expect(body).toMatchObject({ guarantee_type: 'payment_performance_bond', payment_cover: '40' });
    expect(body).not.toHaveProperty('performance_cover');
  });

  it('accepts a decimal comma and sends a dotted, upper-case body', async () => {
    const onSubmit = open({ currency: 'eur', country_code: 'DE' });
    await waitFor(() => expect((screen.getByLabelText(/Currency/) as HTMLInputElement).value).toBe('eur'));
    fireEvent.change(screen.getByLabelText(/Reference/), { target: { value: 'PB-1' } });
    fireEvent.change(screen.getByLabelText(/^Amount/), { target: { value: '1 250,75' } });
    fireEvent.click(submitButton());
    expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ amount: '1250.75', currency: 'EUR', reference: 'PB-1' }));
  });
});
