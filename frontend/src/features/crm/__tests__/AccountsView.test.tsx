// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AccountsView } from '../AccountsView';
import type { Account } from '../api';
import { useAuthStore } from '@/stores/useAuthStore';

const api = vi.hoisted(() => ({
  bulkDeleteAccounts: vi.fn(),
  countSampleAccounts: vi.fn(),
  deleteSampleAccounts: vi.fn(),
  updateAccount: vi.fn(),
  listAccountContacts: vi.fn(),
}));

vi.mock('../api', async (original) => ({ ...(await original<typeof import('../api')>()), ...api }));
vi.mock('@/features/contacts/api', () => ({ fetchContacts: vi.fn().mockResolvedValue({ items: [] }) }));
vi.mock('react-i18next', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-i18next')>()),
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) =>
      String(opts?.defaultValue ?? key).replace(/{{(\w+)}}/g, (_m, name: string) => String(opts?.[name])),
    i18n: { language: 'en' },
  }),
}));

const account = (id: string, name: string, part: Partial<Account> = {}): Account => ({
  id,
  name,
  industry: null,
  size_category: 'sme',
  country: null,
  website: null,
  primary_contact_id: null,
  description: '',
  status: 'active',
  owner_user_id: null,
  tags: [],
  account_type: null,
  market_segment: null,
  created_at: '',
  updated_at: '',
  ...part,
});

const ACCOUNTS = [
  account('a', 'City works', { account_type: 'municipality', market_segment: 'education' }),
  account('b', 'Busy client'),
];

function show(role: string) {
  useAuthStore.setState({ userRole: role });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <AccountsView accounts={ACCOUNTS} />
    </QueryClientProvider>,
  );
}

/** The dialog's confirm button is the last one carrying its label. */
function confirmWith(label: string) {
  const buttons = screen.getAllByRole('button', { name: label });
  fireEvent.click(buttons[buttons.length - 1]!);
}

describe('AccountsView', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.countSampleAccounts.mockResolvedValue({ accounts: 0, kept: 0 });
    api.listAccountContacts.mockResolvedValue([]);
  });

  it('shows the type and segment and saves a changed one', async () => {
    api.updateAccount.mockResolvedValue(ACCOUNTS[0]);
    show('editor');
    expect(screen.getByText('Municipality')).toBeInTheDocument();
    expect(screen.getByText('Education')).toBeInTheDocument();
    fireEvent.click(screen.getByText('City works'));
    fireEvent.change(screen.getByTestId('market-segment-select'), { target: { value: 'renewable_energy' } });
    await waitFor(() => expect(api.updateAccount).toHaveBeenCalledWith('a', { market_segment: 'renewable_energy' }));
  });

  it('asks before a bulk delete and says why an account was kept', async () => {
    api.bulkDeleteAccounts.mockResolvedValue({
      deleted: ['a'],
      refused: [{ id: 'b', name: 'Busy client', holders: [{ kind: 'opportunity', count: 2 }] }],
    });
    show('manager');
    fireEvent.click(screen.getByLabelText('Select all'));
    fireEvent.click(screen.getByRole('button', { name: 'Delete selected (2)' }));
    expect(api.bulkDeleteAccounts).not.toHaveBeenCalled();
    await screen.findByText(/To be deleted: City works, Busy client/);
    confirmWith('Delete account');
    await waitFor(() => expect(api.bulkDeleteAccounts).toHaveBeenCalledWith(['a', 'b']));
    expect(await screen.findByRole('alert')).toHaveTextContent('Busy client (Deals: 2)');
  });

  it('does not let an editor delete, and offers sample removal to an administrator only', async () => {
    api.countSampleAccounts.mockResolvedValue({ accounts: 100, kept: 0 });
    show('editor');
    fireEvent.click(screen.getByRole('button', { name: 'Delete City works' }));
    expect(screen.queryByText('Delete accounts?')).toBeNull();
    expect(api.countSampleAccounts).not.toHaveBeenCalled();
  });

  it('removes sample accounts after confirmation', async () => {
    api.countSampleAccounts.mockResolvedValue({ accounts: 100, kept: 0 });
    api.deleteSampleAccounts.mockResolvedValue({ accounts: 100, kept: 0 });
    show('admin');
    fireEvent.click(await screen.findByRole('button', { name: 'Remove sample accounts' }));
    await screen.findByText(/sample deals, leads and activities: 100/);
    expect(api.deleteSampleAccounts).not.toHaveBeenCalled();
    const dialog = screen.getByRole('alertdialog');
    const buttons = dialog.querySelectorAll('button');
    fireEvent.click(buttons[buttons.length - 1]!);
    await waitFor(() => expect(api.deleteSampleAccounts).toHaveBeenCalledTimes(1));
  });

  it('shows a viewer the type and segment, disabled with the reason', () => {
    show('viewer');
    fireEvent.click(screen.getByText('City works'));
    for (const id of ['account-type-select', 'market-segment-select']) {
      expect(screen.getByTestId(id)).toBeDisabled();
      expect(screen.getByTestId(id).closest('[title]')).toHaveAttribute(
        'title',
        'Only an editor, manager or administrator can do this.',
      );
    }
  });
});
