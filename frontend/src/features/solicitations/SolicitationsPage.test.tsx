import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { SolicitationsPage } from './SolicitationsPage';
import { solicitationsApi, type Solicitation } from './api';
import { usePreferencesStore } from '@/stores/usePreferencesStore';
import { useAuthStore } from '@/stores/useAuthStore';
import { projectsApi } from '@/features/projects/api';
import { ApiError } from '@/shared/lib/api';
import { winLossApi, type BidOutcome } from '@/features/win-loss/api';
import * as guaranteesApi from '@/features/guarantees/api';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, second?: string | { defaultValue?: string }) =>
      typeof second === 'string' ? second : (second?.defaultValue ?? key),
  }),
}));
vi.mock('@/shared/ui/PageHeader', () => ({ PageHeader: () => <div /> }));

const row = (currency: string): Solicitation => ({
  id: 's1',
  title: 'Water main',
  owner_name: 'City',
  currency,
  status: 'screening',
  estimating_approved_at: null,
  bid_decision: 'pending',
  bid_decision_reason: '',
});

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SolicitationsPage />
    </QueryClientProvider>,
  );
}

const page = <T,>(items: T[]) => ({ items, total: items.length, offset: 0, limit: 200 });

beforeEach(() => {
  useAuthStore.setState({ userRole: 'manager' });
  vi.spyOn(solicitationsApi, 'outcome').mockResolvedValue({ entry: null, reason: 'own_price_missing' });
  vi.spyOn(winLossApi, 'list').mockResolvedValue([]);
  vi.spyOn(solicitationsApi, 'offers').mockResolvedValue(
    page([
      { id: 'o1', proponent_name: 'Acme', currency: 'KWD', amount: '1200.500', published_rank: 1, status: 'submitted' },
      { id: 'o2', proponent_name: 'Silent', currency: 'KWD', amount: null, published_rank: null, status: 'submitted' },
    ]),
  );
  vi.spyOn(solicitationsApi, 'results').mockResolvedValue({
    offer_count: 2,
    unknown_amount_count: 1,
    lowest_submitted: [{ offer_id: 'o1', proponent_name: 'Acme', amount: '1200.500', currency: 'KWD' }],
    awards: [{ id: 'a1', lot_code: 'L1', awardee_name: 'Acme', amount: null, currency: 'KWD' }],
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  usePreferencesStore.setState({ numberLocale: 'auto' });
  useAuthStore.setState({ userRole: null });
});

describe('SolicitationsPage', () => {
  it('closes every action to a viewer and says why, instead of failing silently', async () => {
    useAuthStore.setState({ userRole: 'viewer' });
    vi.spyOn(solicitationsApi, 'list').mockResolvedValue(page([row('KWD')]));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Water main' }));
    await screen.findByTestId('offers-tab');
    for (const name of ['New solicitation', 'Approve estimating', 'Bid', 'No bid']) {
      const button = screen.getByRole('button', { name }) as HTMLButtonElement;
      expect(button.disabled, name).toBe(true);
      expect(button.getAttribute('title'), name).toBeTruthy();
    }
    expect((screen.getByLabelText('Our result') as HTMLSelectElement).disabled).toBe(true);
  });

  it('shows unknown amounts as unknown, never as zero, and the award by lot', async () => {
    vi.spyOn(solicitationsApi, 'list').mockResolvedValue(page([row('KWD')]));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Water main' }));
    const tab = await screen.findByTestId('offers-tab');
    await waitFor(() => expect(tab.textContent).toContain('Silent'));
    expect(tab.textContent).toContain('Unknown');
    expect(screen.getByTestId('offers-awards').textContent).toContain('L1: Acme');
    expect(screen.getByTestId('offers-lowest').textContent).toContain('Acme');
  });

  it('creates a solicitation in the chosen currency', async () => {
    vi.spyOn(solicitationsApi, 'list').mockResolvedValue(page([]));
    const create = vi.spyOn(solicitationsApi, 'create').mockResolvedValue(row('JPY'));
    renderPage();
    const form = await screen.findByTestId('solicitation-form');
    const inputs = form.querySelectorAll('input');
    fireEvent.change(inputs[0]!, { target: { value: 'Bridge' } });
    fireEvent.change(inputs[2]!, { target: { value: 'jpy' } });
    fireEvent.click(screen.getByRole('button', { name: 'New solicitation' }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0]![0]).toMatchObject({ title: 'Bridge', currency: 'JPY' });
  });

  it('keeps no-bid disabled until a reason is given, and estimating needs approval', async () => {
    vi.spyOn(solicitationsApi, 'list').mockResolvedValue(page([row('USD')]));
    const decide = vi.spyOn(solicitationsApi, 'bidDecision').mockResolvedValue(row('USD'));
    vi.spyOn(solicitationsApi, 'estimates').mockResolvedValue(page([]));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Water main' }));
    const noBid = (await screen.findByRole('button', { name: 'No bid' })) as HTMLButtonElement;
    expect(noBid.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'margin' } });
    expect(noBid.disabled).toBe(false);
    fireEvent.click(noBid);
    await waitFor(() => expect(decide).toHaveBeenCalledWith('s1', 'no_bid', 'margin'));
    fireEvent.click(screen.getByRole('button', { name: 'Estimate' }));
    expect((await screen.findByRole('button', { name: 'New revision' }) as HTMLButtonElement).disabled).toBe(true);
  });
});

const approved = (currency: string): Solicitation => ({ ...row(currency), estimating_approved_at: '2026-01-05' });

async function openTab(currency: string, tab: string) {
  vi.spyOn(solicitationsApi, 'list').mockResolvedValue(page([approved(currency)]));
  renderPage();
  fireEvent.click(await screen.findByRole('button', { name: 'Water main' }));
  fireEvent.click(screen.getByRole('button', { name: tab }));
}

const set = (label: string, value: string, scope: HTMLElement) =>
  fireEvent.change(within(scope).getByLabelText(label), { target: { value } });

const HELD = {
  id: 'b1',
  reference: 'BB-1',
  currency: 'EUR',
  bid_amount: '2400000.0000',
  face_amount: '120000.0000',
  bid_validity_until: '2027-04-30',
  expiry_date: '2027-03-31',
  extensions: [{ from_expiry: '2027-02-28', to_expiry: '2027-03-31', note: 'owner asked', recorded_on: '2026-12-01' }],
  outcome: 'pending',
  release_status: 'held',
  review_flags: ['expiry_before_validity'],
};

describe('SolicitationsPage wiring', () => {
  it('pre-selects the currency the user works in', async () => {
    usePreferencesStore.setState({ currency: 'CHF' });
    vi.spyOn(solicitationsApi, 'list').mockResolvedValue(page([]));
    renderPage();
    expect(((await screen.findByLabelText('Currency')) as HTMLInputElement).value).toBe('CHF');
  });

  it.each(['KWD', 'JPY'])('lists estimate lines, adds a priced line and approves (%s)', async (currency) => {
    vi.spyOn(solicitationsApi, 'estimates').mockResolvedValue(
      page([{ id: 'e1', revision_no: 1, status: 'draft', currency, totals: { total: '40', unpriced_lines: 1 } }]),
    );
    vi.spyOn(solicitationsApi, 'estimate').mockResolvedValue({
      lines: [
        { id: 'l1', line_no: 1, kind: 'labor', description: 'Trench crew', unit: 'h', quantity: '8', unit_cost: '5', computed_amount: '40' },
        { id: 'l2', line_no: 2, kind: 'material', description: 'Pipe', unit: 'm', quantity: null, unit_cost: null, computed_amount: null },
      ],
    });
    const add = vi.spyOn(solicitationsApi, 'addLine').mockResolvedValue({});
    const approve = vi.spyOn(solicitationsApi, 'approveEstimate').mockResolvedValue({
      id: 'e1', revision_no: 1, status: 'approved', currency, totals: {},
    });
    await openTab(currency, 'Estimate');
    const lines = await screen.findByTestId('estimate-lines');
    await waitFor(() => expect(lines.textContent).toContain('Trench crew'));
    expect(lines.textContent).toContain('Unknown');
    expect(screen.getByTestId('estimate-unpriced').textContent).toContain('1');
    const form = screen.getByTestId('line-form');
    set('Type', 'subcontractor', form);
    set('Description', 'Paving', form);
    set('Quantity', '3', form);
    set('Unit cost', '7', form);
    fireEvent.click(within(form).getByRole('button', { name: 'Add line' }));
    await waitFor(() =>
      expect(add).toHaveBeenCalledWith('e1', {
        kind: 'subcontractor', description: 'Paving', unit: '', quantity: '3', unit_cost: '7', amount: null,
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
    await waitFor(() => expect(approve).toHaveBeenCalledWith('e1'));
  });

  it('carries an approved estimate into the chosen project', async () => {
    vi.spyOn(solicitationsApi, 'estimates').mockResolvedValue(
      page([{ id: 'e1', revision_no: 1, status: 'approved', currency: 'USD', totals: { total: '40' } }]),
    );
    vi.spyOn(solicitationsApi, 'estimate').mockResolvedValue({ lines: [] });
    vi.spyOn(projectsApi, 'list').mockResolvedValue([{ id: 'p1', name: 'Awarded job' }] as never);
    const promote = vi.spyOn(solicitationsApi, 'promoteEstimate').mockResolvedValue({
      id: 'e1', revision_no: 1, status: 'approved', currency: 'USD', totals: {},
    });
    await openTab('USD', 'Estimate');
    const box = await screen.findByTestId('carry-to-project');
    await waitFor(() => expect(box.textContent).toContain('Awarded job'));
    set('Project', 'p1', box);
    fireEvent.click(within(box).getByRole('button', { name: 'Carry into project' }));
    await waitFor(() => expect(promote).toHaveBeenCalledWith('e1', 'p1'));
  });

  it.each(['KWD', 'JPY'])('registers a bond with unknown amounts as null and shows review flags (%s)', async (currency) => {
    vi.spyOn(solicitationsApi, 'bonds').mockResolvedValue(
      page([
        { id: 'b1', reference: 'BB-1', currency, face_amount: '100', outcome: 'lost', release_status: 'held', review_flags: ['release_review'] },
      ]),
    );
    vi.spyOn(solicitationsApi, 'capacity').mockResolvedValue({ programs: [], unassigned_bonds: [] });
    vi.spyOn(solicitationsApi, 'programs').mockResolvedValue(page([]));
    const add = vi.spyOn(solicitationsApi, 'addBond').mockResolvedValue({} as never);
    const release = vi.spyOn(solicitationsApi, 'requestRelease').mockResolvedValue({} as never);
    await openTab(currency, 'Bid bonds');
    const list = await screen.findByTestId('bond-list');
    await waitFor(() => expect(list.textContent).toContain('Release needs review'));
    fireEvent.click(within(list).getByRole('button', { name: 'Request release' }));
    await waitFor(() => expect(release.mock.calls[0]![0]).toBe('b1'));
    const form = screen.getByTestId('bond-form');
    set('Reference', 'BB-2', form);
    set('Bond face amount', '500', form);
    fireEvent.click(within(form).getByRole('button', { name: 'Register bid bond' }));
    await waitFor(() =>
      expect(add).toHaveBeenCalledWith({
        solicitation_id: 's1', currency, reference: 'BB-2', program_id: null, bid_amount: null,
        face_amount: '500', premium: null, reserved_amount: null, expiry_date: null, confirm_over_limit: false,
      }),
    );
  });

  it('records our result without overwriting its reason with the bid reason', async () => {
    const set_ = vi.spyOn(solicitationsApi, 'setOurResult').mockResolvedValue(row('KWD'));
    vi.spyOn(solicitationsApi, 'list').mockResolvedValue(page([{ ...row('KWD'), our_result_reason: 'late form' }]));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Water main' }));
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'margin' } });
    fireEvent.change(screen.getByLabelText('Our result'), { target: { value: 'lost' } });
    await waitFor(() => expect(set_).toHaveBeenCalledWith('s1', 'lost', 'late form'));
  });

  it('saves an offer with its published rank and marks ours', async () => {
    vi.spyOn(solicitationsApi, 'offers').mockResolvedValue(
      page([{ id: 'o1', proponent_name: 'Us', currency: 'JPY', amount: '900', published_rank: 2, status: 'submitted', is_ours: true }]),
    );
    const add = vi.spyOn(solicitationsApi, 'addOffer').mockResolvedValue({} as never);
    await openTab('JPY', 'Offers');
    const tab = await screen.findByTestId('offers-tab');
    await waitFor(() => expect(tab.textContent).toContain('(Our offer)'));
    expect(tab.textContent).toContain('Rank 2');
    set('Proponent', 'Acme', tab);
    set('Rank', '1', tab);
    fireEvent.click(within(tab).getByLabelText('Our offer'));
    fireEvent.click(within(tab).getAllByRole('button', { name: 'Save' })[0]!);
    await waitFor(() =>
      expect(add).toHaveBeenCalledWith('s1', {
        proponent_name: 'Acme', amount: null, currency: 'JPY', published_rank: 1, is_ours: true,
      }),
    );
  });

  it('adds a surety program and records the surety confirmation of a release', async () => {
    vi.spyOn(solicitationsApi, 'bonds').mockResolvedValue(
      page([{ id: 'b1', reference: 'BB-1', currency: 'KWD', face_amount: null, outcome: 'lost', release_status: 'release_requested', review_flags: [] }]),
    );
    vi.spyOn(solicitationsApi, 'capacity').mockResolvedValue({ programs: [], unassigned_bonds: [] });
    vi.spyOn(solicitationsApi, 'programs').mockResolvedValue(page([]));
    const add = vi.spyOn(solicitationsApi, 'addProgram').mockResolvedValue({} as never);
    const confirm = vi.spyOn(solicitationsApi, 'confirmRelease').mockResolvedValue({} as never);
    await openTab('KWD', 'Bid bonds');
    fireEvent.click(await screen.findByRole('button', { name: 'Surety confirmed release' }));
    await waitFor(() => expect(confirm.mock.calls[0]![0]).toBe('b1'));
    const form = screen.getByTestId('program-form');
    set('Surety', 'Gulf Surety', form);
    set('Aggregate limit', '5000.250', form);
    fireEvent.click(within(form).getByRole('button', { name: 'Add surety program' }));
    await waitFor(() =>
      expect(add).toHaveBeenCalledWith({
        surety_name: 'Gulf Surety', currency: 'KWD', aggregate_limit: '5000.250', single_job_limit: null, capacity_confirmed_on: null, facility_id: null,
      }),
    );
  });
});

describe('the last follow-up with the owner', () => {
  it('is shown on the bond and saved from its edit form', async () => {
    vi.spyOn(solicitationsApi, 'list').mockResolvedValue(page([row('USD')]));
    vi.spyOn(solicitationsApi, 'bonds').mockResolvedValue(
      page([{ id: 'b1', reference: 'BB-1', currency: 'USD', face_amount: '100', outcome: 'pending', release_status: 'held', review_flags: [], last_owner_followup: '2026-03-04' }]),
    );
    vi.spyOn(solicitationsApi, 'capacity').mockResolvedValue({ programs: [], unassigned_bonds: [] });
    vi.spyOn(solicitationsApi, 'programs').mockResolvedValue(page([]));
    const save = vi.spyOn(solicitationsApi, 'updateBond').mockResolvedValue({} as never);
    await openTab('USD', 'Bid bonds');
    const list = await screen.findByTestId('bond-list');
    await waitFor(() => expect(list.textContent).toContain('Last follow-up with the owner'));
    fireEvent.click(within(list).getByRole('button', { name: 'Edit' }));
    const form = screen.getByTestId('bond-form');
    set('Last follow-up with the owner', '2026-03-09', form);
    fireEvent.click(within(form).getByRole('button', { name: /Save/ }));
    await waitFor(() => expect(save).toHaveBeenCalledWith('b1', { last_owner_followup: '2026-03-09', confirm_over_limit: false }));
  });
});

describe('surety limits on a bid bond', () => {
  beforeEach(() => {
    vi.spyOn(solicitationsApi, 'list').mockResolvedValue(page([row('USD')]));
    vi.spyOn(solicitationsApi, 'bonds').mockResolvedValue(page([]));
    vi.spyOn(solicitationsApi, 'programs').mockResolvedValue(page([]));
    vi.spyOn(solicitationsApi, 'capacity').mockResolvedValue({
      programs: [
        {
          program_id: 'p1',
          surety_name: 'Surety A',
          currency: 'USD',
          aggregate_limit: '1000000',
          reserved_by_pursuits: '1250000',
          available: '-250000',
          over_committed: '250000',
          single_job_limit: '500000',
          bonds_over_single_job_limit: ['b1'],
          bonds_single_job_unchecked: ['b2'],
          used_by_guarantees: '800000',
          unconfirmed_reservations: 3,
          confirmation_stale: false,
        },
      ],
      unassigned_bonds: [],
    });
  });

  async function openBonds() {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Water main' }));
    fireEvent.click(screen.getByRole('button', { name: 'Bid bonds' }));
    return screen.findByTestId('bond-form');
  }

  it('shows what Available is made of and links a program to its credit line', async () => {
    vi.spyOn(guaranteesApi, 'fetchFacilities').mockResolvedValue([
      { id: 'f1', name: 'Line A', bank_name: 'Surety A', currency: 'USD', limit_amount: '1', expiry_date: null, notes: null },
      { id: 'f2', name: 'Euro line', bank_name: 'B', currency: 'EUR', limit_amount: '1', expiry_date: null, notes: null },
    ]);
    vi.mocked(solicitationsApi.capacity).mockResolvedValue({
      programs: [
        {
          program_id: 'p1',
          surety_name: 'Surety A',
          currency: 'USD',
          aggregate_limit: '10000000',
          used_by_guarantees: '8000000',
          reserved_by_pursuits: '0',
          unconfirmed_reservations: 3,
          available: '2000000',
          over_committed: '0',
          single_job_limit: null,
          bonds_over_single_job_limit: [],
          confirmation_stale: false,
        },
      ],
      unassigned_bonds: [{ id: 'u1', reference: 'BB-FREE' }],
    } as never);
    const add = vi.spyOn(solicitationsApi, 'addProgram').mockResolvedValue({} as never);
    await openBonds();
    const list = screen.getByTestId('capacity-list');
    await waitFor(() => expect(list.textContent).toContain('Used by issued guarantees'));
    expect(list.textContent).toContain('8,000,000');
    expect(list.textContent).toContain('Unconfirmed reservations: 3');
    expect(screen.getByTestId('unassigned-bonds').textContent).toContain('BB-FREE');
    const form = screen.getByTestId('program-form');
    const select = within(form).getByLabelText('Credit line') as HTMLSelectElement;
    await waitFor(() => expect(select.options.length).toBe(2));
    fireEvent.change(select, { target: { value: 'f1' } });
    fireEvent.change(form.querySelector('input')!, { target: { value: 'Surety A' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add surety program' }));
    await waitFor(() => expect(add).toHaveBeenCalled());
    expect(add.mock.calls[0]![0].facility_id).toBe('f1');
  });

  it('disables the bond and program actions for a viewer and says why', async () => {
    useAuthStore.setState({ userRole: 'viewer' });
    const add = vi.spyOn(solicitationsApi, 'addBond');
    const form = await openBonds();
    fireEvent.change(form.querySelector('input')!, { target: { value: 'BB-1' } });
    const register = screen.getByRole('button', { name: 'Register bid bond' }) as HTMLButtonElement;
    expect(register.disabled).toBe(true);
    expect(register.title).toContain('editor');
    const programForm = screen.getByTestId('program-form');
    fireEvent.change(programForm.querySelector('input')!, { target: { value: 'Surety B' } });
    expect((screen.getByRole('button', { name: 'Add surety program' }) as HTMLButtonElement).disabled).toBe(true);
    expect(add).not.toHaveBeenCalled();
  });

  it('reads a bond amount the way the locale writes it and saves once per click', async () => {
    usePreferencesStore.setState({ numberLocale: 'de-DE' });
    const addBond = vi.spyOn(solicitationsApi, 'addBond').mockReturnValue(new Promise<never>(() => {}));
    const addProgram = vi.spyOn(solicitationsApi, 'addProgram').mockReturnValue(new Promise<never>(() => {}));
    const form = await openBonds();
    set('Reference', 'BB-1', form);
    set('Amount', '1.250', form);
    const programForm = screen.getByTestId('program-form');
    set('Surety', 'Gulf Surety', programForm);
    set('Aggregate limit', '2.000,50', programForm);
    for (const button of [
      within(form).getByRole('button', { name: 'Register bid bond' }),
      within(programForm).getByRole('button', { name: 'Add surety program' }),
    ]) {
      fireEvent.click(button);
      await new Promise((r) => setTimeout(r, 30));
      fireEvent.click(button);
      await new Promise((r) => setTimeout(r, 30));
    }
    expect(addBond).toHaveBeenCalledTimes(1);
    expect(addBond.mock.calls[0]![0].bid_amount).toBe('1250');
    expect(addProgram).toHaveBeenCalledTimes(1);
    expect(addProgram.mock.calls[0]![0].aggregate_limit).toBe('2000.50');
  });

  it('shows which bonds are over the single-job limit', async () => {
    vi.spyOn(solicitationsApi, 'bonds').mockResolvedValue(
      page([
        {
          id: 'b1',
          reference: 'BB-9',
          currency: 'USD',
          face_amount: '800000',
          outcome: 'pending',
          release_status: 'held',
          review_flags: [],
        },
        {
          id: 'b2',
          reference: 'BB-10',
          currency: 'USD',
          face_amount: '50000',
          outcome: 'pending',
          release_status: 'held',
          review_flags: [],
        },
      ]),
    );
    await openBonds();
    await waitFor(() => expect(screen.getByTestId('bond-list').textContent).toContain('Over the single-job limit of'));
    expect(screen.getByTestId('bond-list').textContent).toContain('not checked, bid amount unknown');
    expect(screen.getByTestId('capacity-list').textContent).toContain('Over the single-job limit of');
    expect(screen.getByTestId('capacity-list').textContent).toContain('not checked, bid amount unknown: 1');
  });

  it('names the over-commitment and saves over a limit only after a confirmation', async () => {
    const refusal = new ApiError(409, 'Conflict', {
      detail: {
        reason: 'bond_over_capacity',
        warnings: [{ code: 'over_aggregate_limit', limit: '1000000', amount: '1250000', over_by: '250000', currency: 'USD' }],
      },
    });
    const add = vi.spyOn(solicitationsApi, 'addBond').mockRejectedValueOnce(refusal).mockResolvedValue({} as never);
    const form = await openBonds();
    await waitFor(() => expect(screen.getByTestId('capacity-list').textContent).toContain('Over-committed by'));
    expect(screen.getByTestId('capacity-list').textContent).not.toContain('Available');
    fireEvent.change(form.querySelector('input')!, { target: { value: 'BB-1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Register bid bond' }));
    expect((await screen.findByRole('alert')).textContent).toContain('over its aggregate limit');
    fireEvent.click(screen.getByRole('button', { name: 'Save anyway' }));
    await waitFor(() => expect(add).toHaveBeenCalledTimes(2));
    expect(add.mock.calls[0]![0].confirm_over_limit).toBe(false);
    expect(add.mock.calls[1]![0].confirm_over_limit).toBe(true);
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
  });

  it('sends only what was changed on a bond and asks again before going over a limit', async () => {
    vi.spyOn(solicitationsApi, 'bonds').mockResolvedValue(page([HELD]));
    const refusal = new ApiError(409, 'Conflict', {
      detail: {
        reason: 'bond_over_capacity',
        warnings: [{ code: 'over_aggregate_limit', limit: '500000', amount: '512500', over_by: '12500', currency: 'EUR' }],
      },
    });
    const update = vi.spyOn(solicitationsApi, 'updateBond').mockRejectedValueOnce(refusal).mockResolvedValue({} as never);
    await openTab('EUR', 'Bid bonds');
    fireEvent.click(within(await screen.findByTestId('bond-list')).getByRole('button', { name: 'Edit' }));
    const form = screen.getByTestId('bond-form');
    expect(within(form).queryByLabelText('Expiry date')).toBeNull();
    expect((within(form).getByLabelText('Amount') as HTMLInputElement).value).toBe('2400000');
    set('Amount', '2650000', form);
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    await screen.findByRole('alert');
    fireEvent.click(screen.getByRole('button', { name: 'Save anyway' }));
    await waitFor(() => expect(update).toHaveBeenCalledTimes(2));
    // The face amount is left out, so the server derives it from the new bid.
    expect(update.mock.calls[1]).toEqual(['b1', { bid_amount: '2650000', confirm_over_limit: true }]);
  });

  it('extends a bond only to a later date and shows the earlier extensions', async () => {
    vi.spyOn(solicitationsApi, 'bonds').mockResolvedValue(page([HELD]));
    const extend = vi.spyOn(solicitationsApi, 'extendBond').mockResolvedValue({} as never);
    await openTab('EUR', 'Bid bonds');
    expect((await screen.findByTestId('extensions-BB-1')).textContent).toContain('owner asked');
    fireEvent.click(within(screen.getByTestId('bond-list')).getByRole('button', { name: 'Extend' }));
    const form = screen.getByTestId('extend-form');
    set('New expiry date', '2027-03-31', form);
    expect((within(form).getByRole('button', { name: 'Extend' }) as HTMLButtonElement).disabled).toBe(true);
    set('New expiry date', '2027-06-30', form);
    fireEvent.click(within(form).getByRole('button', { name: 'Extend' }));
    await waitFor(() => expect(extend).toHaveBeenCalledWith('b1', { expiry_date: '2027-06-30', note: '' }));
  });

  it('offers no edit or extension on a released bond', async () => {
    vi.spyOn(solicitationsApi, 'bonds').mockResolvedValue(page([{ ...HELD, release_status: 'released_confirmed' }]));
    await openTab('EUR', 'Bid bonds');
    const list = await screen.findByTestId('bond-list');
    await waitFor(() => expect(list.textContent).toContain('BB-1'));
    expect(within(list).queryByRole('button')).toBeNull();
  });

  it('awards an offer with its amount as a proposal', async () => {
    const award = vi.spyOn(solicitationsApi, 'setAward').mockResolvedValue({} as never);
    await openTab('KWD', 'Offers');
    const tab = await screen.findByTestId('offers-tab');
    await waitFor(() => expect(within(tab).getByRole('option', { name: 'Acme' })).toBeTruthy());
    set('Offers', 'o1', tab);
    expect((within(tab).getByLabelText('Award amount') as HTMLInputElement).value).toBe('1200.5');
    await waitFor(() => expect(within(tab).getByTestId('offers-awards').textContent).toContain('L1'));
    fireEvent.click(within(tab).getAllByRole('button', { name: 'Save' })[1]!);
    await waitFor(() =>
      expect(award).toHaveBeenCalledWith('s1', { lot_code: '', awardee_name: 'Acme', offer_id: 'o1', amount: '1200.5' }),
    );
  });

  it('says why a decided bid is not in the bid outcomes and links an entry kept by hand', async () => {
    const lost = { ...approved('EUR'), our_result: 'lost' };
    vi.spyOn(solicitationsApi, 'list').mockResolvedValue(page([lost]));
    const hand = {
      id: 'w1', title: 'Main, by hand', client_name: '', currency: 'EUR', our_price: '100', winning_price: null, outcome: 'lost',
    } as BidOutcome;
    vi.spyOn(winLossApi, 'list').mockResolvedValue([hand, { ...hand, id: 'w2', title: 'Taken', solicitation_id: 's9' }]);
    const link = vi.spyOn(solicitationsApi, 'linkOutcome').mockResolvedValue({} as never);
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Water main' }));
    const box = await screen.findByTestId('outcome-row');
    expect(box.textContent).toContain('Record our own offer with its amount first.');
    await waitFor(() => expect(box.textContent).toContain('Main, by hand'));
    expect(box.textContent).not.toContain('Taken');
    set('Link an existing entry', 'w1', box);
    fireEvent.click(within(box).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(link).toHaveBeenCalledWith('s1', 'w1'));
  });
});
