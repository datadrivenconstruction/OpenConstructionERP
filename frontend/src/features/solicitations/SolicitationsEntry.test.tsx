// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Typing and saving on the Solicitations page: amounts per locale, double clicks, awards, carry-over. */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { projectsApi } from '@/features/projects/api';
import { useAuthStore } from '@/stores/useAuthStore';
import { usePreferencesStore } from '@/stores/usePreferencesStore';
import { SolicitationsPage } from './SolicitationsPage';
import { solicitationsApi, type Estimate, type Solicitation } from './api';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, second?: string | { defaultValue?: string }) =>
      typeof second === 'string' ? second : (second?.defaultValue ?? key),
  }),
}));
vi.mock('@/shared/ui/PageHeader', () => ({ PageHeader: () => <div /> }));

const row: Solicitation = {
  id: 's1',
  title: 'Water main',
  owner_name: 'City',
  currency: 'USD',
  status: 'estimating',
  estimating_approved_at: '2026-01-05',
  bid_decision: 'pending',
  bid_decision_reason: '',
};
const page = <T,>(items: T[]) => ({ items, total: items.length, offset: 0, limit: 200 });
const never = () => new Promise<never>(() => {});
const estimate = (over: Partial<Estimate> = {}): Estimate => ({
  id: 'e1', revision_no: 1, status: 'draft', currency: 'USD', totals: { total: '40', unpriced_lines: 0 }, ...over,
});

let qc: QueryClient;
async function openPage(tab?: string, over: Partial<Solicitation> = {}) {
  vi.spyOn(solicitationsApi, 'list').mockResolvedValue(page([{ ...row, ...over }]));
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <SolicitationsPage />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole('button', { name: 'Water main' }));
  if (tab) fireEvent.click(screen.getByRole('button', { name: tab }));
}
const type = (label: string, value: string, scope: HTMLElement) =>
  fireEvent.change(within(scope).getByLabelText(label), { target: { value } });

/** Click, let the page re-render, click again: how a double click arrives in a browser. */
async function clickTwice(button: HTMLElement) {
  fireEvent.click(button);
  await new Promise((r) => setTimeout(r, 30));
  fireEvent.click(button);
  await new Promise((r) => setTimeout(r, 30));
}

beforeEach(() => {
  useAuthStore.setState({ userRole: 'manager' });
  vi.spyOn(solicitationsApi, 'offers').mockResolvedValue(page([]));
  vi.spyOn(solicitationsApi, 'results').mockResolvedValue({
    offer_count: 0,
    unknown_amount_count: 0,
    lowest_submitted: [],
    awards: [{ id: 'a1', lot_code: 'L1', awardee_name: 'Acme', amount: '5', currency: 'USD' }],
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  usePreferencesStore.setState({ numberLocale: 'auto' });
  useAuthStore.setState({ userRole: null });
});

describe('typed amounts', () => {
  it.each([
    ['de-DE', '1.250', '1250'],
    ['de-DE', '1250,50', '1250.50'],
    ['en-US', '1.250', '1.250'],
    ['en-US', '1,250', '1250'],
  ] as const)('reads an offer amount the way %s writes it (%s)', async (numberLocale, typed, sent) => {
    usePreferencesStore.setState({ numberLocale });
    const add = vi.spyOn(solicitationsApi, 'addOffer').mockResolvedValue({} as never);
    await openPage();
    const tab = await screen.findByTestId('offers-tab');
    type('Proponent', 'Acme', tab);
    type('Amount', typed, tab);
    fireEvent.click(within(tab).getAllByRole('button', { name: 'Save' })[0]!);
    await waitFor(() => expect(add).toHaveBeenCalled());
    expect(add.mock.calls[0]![1].amount).toBe(sent);
  });

  it('reads estimate lines the same way and does not send text that is not a number', async () => {
    usePreferencesStore.setState({ numberLocale: 'de-DE' });
    vi.spyOn(solicitationsApi, 'estimates').mockResolvedValue(page([estimate()]));
    vi.spyOn(solicitationsApi, 'estimate').mockResolvedValue({ lines: [] });
    const add = vi.spyOn(solicitationsApi, 'addLine').mockResolvedValue({});
    await openPage('Estimate');
    const form = await screen.findByTestId('line-form');
    type('Description', 'Pipe', form);
    type('Quantity', '1.250', form);
    type('Unit cost', '48,60', form);
    type('Amount', 'about 5', form);
    const button = within(form).getByRole('button', { name: 'Add line' }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    type('Amount', '', form);
    fireEvent.click(button);
    await waitFor(() => expect(add).toHaveBeenCalled());
    expect(add.mock.calls[0]![1]).toMatchObject({ quantity: '1250', unit_cost: '48.60', amount: null });
  });
});

describe('a double click saves once', () => {
  it('for a new solicitation', async () => {
    const create = vi.spyOn(solicitationsApi, 'create').mockImplementation(never);
    await openPage();
    const form = screen.getByTestId('solicitation-form');
    type('Title', 'Bridge', form);
    await clickTwice(within(form).getByRole('button', { name: 'New solicitation' }));
    expect(create).toHaveBeenCalledTimes(1);
  });

  it('for an offer and an award', async () => {
    const add = vi.spyOn(solicitationsApi, 'addOffer').mockImplementation(never);
    const award = vi.spyOn(solicitationsApi, 'setAward').mockImplementation(never);
    await openPage();
    const tab = await screen.findByTestId('offers-tab');
    await waitFor(() => expect(tab.textContent).toContain('L1: Acme'));
    type('Proponent', 'Acme', tab);
    type('Lot', 'L2', tab);
    type('Awards by lot', 'Acme', tab);
    const [saveOffer, saveAward] = within(tab).getAllByRole('button', { name: 'Save' });
    await clickTwice(saveOffer!);
    await clickTwice(saveAward!);
    expect(add).toHaveBeenCalledTimes(1);
    expect(award).toHaveBeenCalledTimes(1);
  });

  it('for a revision, a line and an approval', async () => {
    vi.spyOn(solicitationsApi, 'estimates').mockResolvedValue(page([estimate()]));
    vi.spyOn(solicitationsApi, 'estimate').mockResolvedValue({ lines: [] });
    const revision = vi.spyOn(solicitationsApi, 'newEstimate').mockImplementation(never);
    const approve = vi.spyOn(solicitationsApi, 'approveEstimate').mockImplementation(never);
    const add = vi.spyOn(solicitationsApi, 'addLine').mockImplementation(never);
    await openPage('Estimate');
    const form = await screen.findByTestId('line-form');
    await clickTwice(screen.getByRole('button', { name: 'New revision' }));
    await clickTwice(within(form).getByRole('button', { name: 'Approve' }));
    type('Amount', '500000', form);
    await clickTwice(within(form).getByRole('button', { name: 'Add line' }));
    expect(revision).toHaveBeenCalledTimes(1);
    expect(approve).toHaveBeenCalledTimes(1);
    expect(add).toHaveBeenCalledTimes(1);
  });

  it('for a bid decision', async () => {
    const decide = vi.spyOn(solicitationsApi, 'bidDecision').mockImplementation(never);
    await openPage();
    await clickTwice(screen.getByRole('button', { name: 'Bid' }));
    expect(decide).toHaveBeenCalledTimes(1);
  });
});

describe('estimate lines', () => {
  const line = {
    id: 'l1', line_no: 1, kind: 'labor', description: 'Crew', unit: 'h', quantity: '8', unit_cost: '5', computed_amount: '40',
  };

  it('can be deleted from a draft', async () => {
    vi.spyOn(solicitationsApi, 'estimates').mockResolvedValue(page([estimate()]));
    vi.spyOn(solicitationsApi, 'estimate').mockResolvedValue({ lines: [line] });
    const remove = vi.spyOn(solicitationsApi, 'deleteLine').mockResolvedValue(undefined);
    await openPage('Estimate');
    fireEvent.click(await screen.findByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith('l1'));
  });

  it('cannot be deleted from an approved estimate, nor by an editor', async () => {
    vi.spyOn(solicitationsApi, 'estimates').mockResolvedValue(page([estimate({ status: 'approved' })]));
    vi.spyOn(solicitationsApi, 'estimate').mockResolvedValue({ lines: [line] });
    vi.spyOn(projectsApi, 'list').mockResolvedValue([]);
    await openPage('Estimate');
    const lines = await screen.findByTestId('estimate-lines');
    await waitFor(() => expect(lines.textContent).toContain('Crew'));
    expect(within(lines).queryByRole('button')).toBeNull();
    cleanup();

    useAuthStore.setState({ userRole: 'editor' });
    vi.spyOn(solicitationsApi, 'estimates').mockResolvedValue(page([estimate()]));
    await openPage('Estimate');
    const button = (await screen.findByRole('button', { name: 'Delete' })) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
  });
});

describe('carry-over', () => {
  it('asks to confirm unpriced lines and refreshes the bills of the project', async () => {
    vi.spyOn(solicitationsApi, 'estimates').mockResolvedValue(
      page([estimate({ status: 'approved', totals: { total: '40', unpriced_lines: 2 } })]),
    );
    vi.spyOn(solicitationsApi, 'estimate').mockResolvedValue({ lines: [] });
    vi.spyOn(projectsApi, 'list').mockResolvedValue([{ id: 'p1', name: 'Awarded job', currency: 'USD' }] as never);
    const promote = vi.spyOn(solicitationsApi, 'promoteEstimate').mockResolvedValue(estimate());
    await openPage('Estimate');
    const box = await screen.findByTestId('carry-to-project');
    await waitFor(() => expect(box.textContent).toContain('Awarded job (USD)'));
    const refreshed = vi.spyOn(qc, 'invalidateQueries');
    type('Project', 'p1', box);
    const carry = within(box).getByRole('button', { name: 'Carry into project' }) as HTMLButtonElement;
    expect(carry.disabled).toBe(true);
    fireEvent.click(within(box).getByRole('checkbox'));
    fireEvent.click(carry);
    await waitFor(() => expect(promote).toHaveBeenCalledWith('e1', 'p1', true));
    await waitFor(() => expect(refreshed).toHaveBeenCalledWith({ queryKey: ['boqs', 'p1'] }));
  });
});

describe('awards', () => {
  it('asks before replacing the winner of a lot, keeps its currency and clears the form', async () => {
    const award = vi.spyOn(solicitationsApi, 'setAward').mockResolvedValue({});
    await openPage();
    const tab = await screen.findByTestId('offers-tab');
    await waitFor(() => expect(tab.textContent).toContain('L1: Acme'));
    type('Lot', ' l1', tab);
    type('Awards by lot', 'Best Co', tab);
    fireEvent.click(within(tab).getAllByRole('button', { name: 'Save' })[1]!);
    const dialog = await screen.findByRole('alertdialog');
    expect(award).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(award).toHaveBeenCalledWith('s1', { lot_code: ' l1', awardee_name: 'Best Co' }));
    await waitFor(() => expect((within(tab).getByLabelText('Lot') as HTMLInputElement).value).toBe(''));
    expect((within(tab).getByLabelText('Awards by lot') as HTMLInputElement).value).toBe('');
  });

  it('deletes an award after a confirmation', async () => {
    const remove = vi.spyOn(solicitationsApi, 'deleteAward').mockResolvedValue(undefined);
    await openPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Delete' }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith('s1', 'a1'));
  });
});

describe('manager decisions', () => {
  const reason = 'Only a manager or administrator can do this.';
  const bond = {
    id: 'b1', reference: 'BB-1', currency: 'USD', face_amount: '100', outcome: 'lost', release_status: 'release_requested', review_flags: [],
  };

  it.each([
    ['viewer', true],
    ['editor', true],
    ['manager', false],
    ['admin', false],
  ])('are closed with a reason below manager (%s)', async (userRole, closed) => {
    useAuthStore.setState({ userRole });
    vi.spyOn(solicitationsApi, 'estimates').mockResolvedValue(page([estimate()]));
    vi.spyOn(solicitationsApi, 'estimate').mockResolvedValue({ lines: [] });
    vi.spyOn(solicitationsApi, 'bonds').mockResolvedValue(page([bond]));
    vi.spyOn(solicitationsApi, 'capacity').mockResolvedValue({ programs: [], unassigned_bonds: [] });
    vi.spyOn(solicitationsApi, 'programs').mockResolvedValue(page([]));
    const check = (button: HTMLElement) => {
      expect((button as HTMLButtonElement).disabled).toBe(closed);
      expect(button.getAttribute('title')).toBe(closed ? reason : null);
    };
    await openPage();
    const tab = await screen.findByTestId('offers-tab');
    check(await within(tab).findByRole('button', { name: 'Delete' }));
    type('Awards by lot', 'Best Co', tab);
    check(within(tab).getAllByRole('button', { name: 'Save' })[1]!);
    fireEvent.click(screen.getByRole('button', { name: 'Estimate' }));
    check(await screen.findByRole('button', { name: 'Approve' }));
    fireEvent.click(screen.getByRole('button', { name: 'Bid bonds' }));
    check(await screen.findByRole('button', { name: 'Surety confirmed release' }));
  });
});

describe('recorded facts', () => {
  it('closes the bid decision once the result is known', async () => {
    await openPage(undefined, { status: 'awarded' });
    expect((screen.getByRole('button', { name: 'Bid' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('lists what the validation rules found', async () => {
    vi.spyOn(solicitationsApi, 'validation').mockResolvedValue({
      findings: [{ rule_id: 'solicitations.rank_once', severity: 'warning', message: 'x', element_ref: '1' }],
    });
    await openPage();
    expect((await screen.findByTestId('solicitation-findings')).textContent).toBe('Several offers have the same rank: 1');
  });
});
