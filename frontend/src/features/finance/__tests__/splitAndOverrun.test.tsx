// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Splitting one document exactly, approving above an order with a reason, and the finding texts. */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { TFunction } from 'i18next';
import { ApiError } from '@/shared/lib/api';
import { ApproveOverCommitmentDialog, overridableRefusal } from '../ApproveOverCommitmentDialog';
import { CaptureSplitEditor, isZero, splitPayload, toSplitLines, unallocated } from '../CaptureSplitEditor';
import { findingText } from '../captureFindings';

vi.mock('@/features/projects/api', () => ({
  projectsApi: { list: vi.fn().mockResolvedValue([{ id: 'p1', name: 'Tower' }, { id: 'p2', name: 'School' }]) },
}));
vi.mock('@/shared/lib/api', async (original) => ({
  ...(await original<typeof import('@/shared/lib/api')>()),
  apiGet: vi.fn().mockResolvedValue({ items: [] }),
}));
vi.mock('react-i18next', async (original) => ({
  ...(await original<typeof import('react-i18next')>()),
  useTranslation: () => ({ t: translate, i18n: { language: 'en' } }),
}));

const translate = ((key: string, opts?: Record<string, unknown>) =>
  String(opts?.defaultValue ?? key).replace(/{{(\w+)}}/g, (_m, name: string) =>
    String(opts?.[name]),
  )) as unknown as TFunction;

const BILL = [
  { description: 'Fuel', amount: '100.10', project_id: 'p1' },
  { description: 'Refund', amount: '-20.05', project_id: 'p2' },
];

describe('split of one document', () => {
  it('computes what is left exactly, refunds included', () => {
    const lines = toSplitLines(BILL);
    expect(unallocated('80.05', lines)).toMatch(/^0(\.0+)?$/);
    expect(isZero(unallocated('80.06', lines))).toBe(false);
    expect(unallocated('80.05', [{ ...lines[0]!, amount: 'x' }])).toBeNull();
  });

  it('sends amounts as strings and blanks as null', () => {
    expect(splitPayload(toSplitLines(BILL))[1]).toMatchObject({
      amount: '-20.05',
      project_id: 'p2',
      cost_code: null,
      cost_type: null,
      ledger_account_code: null,
    });
  });

  it('counts lines that were changed back as saved', async () => {
    const onDirty = vi.fn();
    render(
      <QueryClientProvider client={new QueryClient()}>
        <CaptureSplitEditor
          items={BILL} net="80.05" currency="USD" projectId="p1" editable saving={false} onSave={vi.fn()} onDirtyChange={onDirty}
        />
      </QueryClientProvider>,
    );
    const net = screen.getAllByLabelText('Net')[0]!;
    fireEvent.change(net, { target: { value: '90' } });
    await waitFor(() => expect(onDirty).toHaveBeenLastCalledWith(true));
    fireEvent.change(net, { target: { value: '100.1' } });
    await waitFor(() => expect(onDirty).toHaveBeenLastCalledWith(false));
  });

  it('saves only once the lines add up, and the added line takes the rest', async () => {
    const onSave = vi.fn();
    render(
      <QueryClientProvider client={new QueryClient()}>
        <CaptureSplitEditor
          items={BILL}
          net="100.00"
          currency="USD"
          projectId="p1"
          editable
          saving={false}
          onSave={onSave}
        />
      </QueryClientProvider>,
    );
    expect(screen.getByTestId('split-rest')).toHaveAttribute('role', 'alert');
    expect(screen.getByTestId('split-no-account')).toHaveTextContent('Lines without a ledger account: 2');
    fireEvent.click(screen.getByRole('button', { name: 'Add line' }));
    expect(screen.getAllByLabelText('Net')[2]).toHaveValue(19.95);
    fireEvent.click(screen.getByTestId('split-save'));
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    expect(onSave.mock.calls[0]![0].map((l: { amount: string }) => l.amount)).toEqual(['100.10', '-20.05', '19.95']);
  });
});

describe('approving above the order', () => {
  it('offers a reason only when the server allows it', () => {
    const error = (detail: object) => new ApiError(422, 'Unprocessable', { detail });
    expect(overridableRefusal(error({ override_allowed: true, message: 'over by 1.79' }))).toBe('over by 1.79');
    expect(overridableRefusal(error({ override_allowed: false, message: 'no' }))).toBeNull();
    expect(overridableRefusal(new Error('x'))).toBeNull();
  });

  it('needs a non-blank reason', () => {
    const onApprove = vi.fn();
    render(<ApproveOverCommitmentDialog refusal="over by 1.79" pending={false} onApprove={onApprove} onClose={vi.fn()} />);
    fireEvent.change(screen.getByTestId('approve-over-reason'), { target: { value: '   ' } });
    expect(screen.getByTestId('approve-over-submit')).toBeDisabled();
    fireEvent.change(screen.getByTestId('approve-over-reason'), { target: { value: ' Freight ' } });
    fireEvent.click(screen.getByTestId('approve-over-submit'));
    expect(onApprove).toHaveBeenCalledWith('Freight');
  });
});

it('names where an assumed currency came from', () => {
  const t = ((key: string, o: Record<string, unknown>) => `${key}|${String(o.source ?? o.defaultValue)}`) as unknown as TFunction;
  expect(
    findingText(t, { severity: 'warning', code: 'currency_assumed', message: 'm', field: null, params: { source: 'project' } }),
  ).toBe('finance.inbox.finding_currency_assumed|finance.inbox.currency_from_project|the project');
});
