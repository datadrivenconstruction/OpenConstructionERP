// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Recording an outside approval needs its date, its party and evidence or a
// reason, and a certified period is shown and confirmed before it is sent again.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ApiError } from '@/shared/lib/api';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: { defaultValue?: string }) => opts?.defaultValue ?? key,
    i18n: { language: 'en' },
  }),
  Trans: ({ children }: { children?: unknown }) => children ?? null,
  initReactI18next: { type: '3rdParty', init: () => undefined },
}));

vi.mock('@/features/documents/api', () => ({
  fetchDocuments: vi.fn(() => Promise.resolve({ items: [], total: 0, offset: 0, limit: 100 })),
  uploadDocument: vi.fn(),
}));

const record = vi.fn();
vi.mock('./api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api')>()),
  recordExternalApproval: (...args: unknown[]) => record(...args),
}));

import { RecordExternalApprovalDialog } from './RecordExternalApprovalDialog';

const onClose = vi.fn();

function open() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RecordExternalApprovalDialog orderId="co-1" projectId="p-1" boqs={[]} onClose={onClose} />
    </QueryClientProvider>,
  );
  return client;
}

const send = () => screen.getByRole('button', { name: 'Record as approved outside' });

beforeEach(() => {
  record.mockReset();
  onClose.mockReset();
});
afterEach(cleanup);

describe('RecordExternalApprovalDialog', () => {
  it('stays disabled until the date, the party and a reason or document are there', () => {
    open();
    expect(send()).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/Original approval date/), { target: { value: '2026-03-10' } });
    fireEvent.change(screen.getByLabelText(/Approved by/), { target: { value: 'Town council' } });
    expect(send()).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/Reason why there is no document/), { target: { value: 'Lost' } });
    expect(send()).toBeEnabled();
  });

  it('says before the click that the author alone needs a document', () => {
    open();
    expect(screen.getByText(/recorded by someone other than the person who created or submitted/)).toBeInTheDocument();
  });

  it('makes the register totals and the schedule list stale', async () => {
    record.mockResolvedValueOnce({});
    const client = open();
    const keys = [['changeorders-summary', 'p-1'], ['schedule', 'approved-changes', 's-1']];
    keys.forEach((key) => client.setQueryData(key, {}));
    fireEvent.change(screen.getByLabelText(/Original approval date/), { target: { value: '2026-03-10' } });
    fireEvent.change(screen.getByLabelText(/Approved by/), { target: { value: 'Town council' } });
    fireEvent.change(screen.getByLabelText(/Reason why there is no document/), { target: { value: 'Lost' } });
    fireEvent.click(send());
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    keys.forEach((key) => expect(client.getQueryState(key)?.isInvalidated).toBe(true));
  });

  it('shows the certified period and sends again only once it is confirmed', async () => {
    record.mockRejectedValueOnce(
      new ApiError(409, 'Conflict', {
        detail: { error: 'period_already_certified', message: 'PC-3 is certified', suggestion: 'Check first' },
      }),
    );
    record.mockResolvedValueOnce({});
    open();
    fireEvent.change(screen.getByLabelText(/Original approval date/), { target: { value: '2026-03-10' } });
    fireEvent.change(screen.getByLabelText(/Approved by/), { target: { value: 'Town council' } });
    fireEvent.change(screen.getByLabelText(/Reason why there is no document/), { target: { value: 'Lost' } });
    fireEvent.click(send());

    expect(await screen.findByText('PC-3 is certified')).toBeInTheDocument();
    expect(record.mock.calls[0]?.[1]).toMatchObject({ confirm_closed_period: false });
    expect(send()).toBeDisabled();
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.click(send());
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(record.mock.calls[1]?.[1]).toMatchObject({ confirm_closed_period: true, approved_on: '2026-03-10' });
  });
});
