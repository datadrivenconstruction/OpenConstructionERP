// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The scope list as an estimator reads it: how much is measured, what is still
// open, what is wrong, and an exclusion that cannot be saved without a reason.

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('react-i18next', async () => (await import('@/features/engineering_brief/__tests__/i18nMock')).i18nMockModule);
vi.mock('../scopeApi', async (original) => ({
  ...(await original<typeof import('../scopeApi')>()),
  fetchScope: vi.fn(),
  createScopeItem: vi.fn(),
  copyScopeExclusions: vi.fn(),
}));

import { ScopePanel } from '../components/ScopePanel';
import * as api from '../scopeApi';

const mocked = vi.mocked(api);

function item(over: Partial<api.ScopeItem>): api.ScopeItem {
  return {
    id: 'i1', trade: 'Pipework', zone: '', title: 'Lay pipe', unit: 'm', responsibility: 'own', reason: '', package_id: null,
    measurement_group: 'Pipe DN50', boq_position_id: null, status: 'reviewed', quantity: '320.000000', measurement_count: 2,
    foreign_units: [], boq_lines: [], ...over,
  };
}

function list(over: Partial<api.ScopeList> = {}): api.ScopeList {
  return {
    items: [
      item({}),
      item({ id: 'i2', title: 'Flushing', status: 'pending', quantity: null, measurement_group: '' }),
      item({ id: 'i3', title: 'Steel pipe', responsibility: 'others' }),
      item({ id: 'i4', title: 'Trenching', status: 'excluded', responsibility: 'excluded', reason: 'Civil works contract', quantity: null }),
    ],
    progress: { total: 4, in_scope: 3, done: 2, percent: 66, pending: 1, measured: 0, reviewed: 2, unresolved: 0, excluded: 1 },
    findings: [
      { rule: 'takeoff.scope.pending', severity: 'warning', code: 'pending', item_id: 'i2', params: { title: 'Flushing' } },
      { rule: 'takeoff.scope.priced_but_by_others', severity: 'warning', code: 'priced_but_by_others', item_id: 'i3', params: { title: 'Steel pipe', line: '01.020' } },
    ],
    groups: ['Pipe DN50'],
    packages: [],
    basis: 'draft',
    ...over,
  };
}

function renderPanel() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ScopePanel projectId="p1" />
    </QueryClientProvider>,
  );
}

beforeEach(() => vi.clearAllMocks());

describe('ScopePanel', () => {
  it('says how much is measured, what is open and what others supply but the BOQ prices', async () => {
    mocked.fetchScope.mockResolvedValue(list());
    renderPanel();
    expect((await screen.findByTestId('scope-progress')).textContent).toBe('2 of 3 items measured (66 %)');
    const findings = within(screen.getByTestId('scope-findings'));
    expect(findings.getByText('Steel pipe: Supplied by others, but BOQ line 01.020 carries a price')).toBeTruthy();
    expect(findings.queryByText(/Flushing/)).toBeNull();
    fireEvent.click(screen.getByRole('checkbox'));
    expect(screen.getByTestId('scope-row-i2')).toBeTruthy();
    expect(screen.queryByTestId('scope-row-i1')).toBeNull();
  });

  it('does not save an exclusion without a reason', async () => {
    mocked.fetchScope.mockResolvedValue(list({ items: [] }));
    mocked.createScopeItem.mockResolvedValue(list());
    renderPanel();
    fireEvent.click(await screen.findByTestId('scope-add'));
    fireEvent.change(document.getElementById('scope-title')!, { target: { value: 'Trenching' } });
    fireEvent.change(document.getElementById('scope-unit')!, { target: { value: 'm3' } });
    fireEvent.change(document.getElementById('scope-by')!, { target: { value: 'excluded' } });
    const save = screen.getByTestId('scope-save') as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    expect(screen.getByText('Give a reason for the exclusion.')).toBeTruthy();
    fireEvent.change(document.getElementById('scope-reason')!, { target: { value: 'Civil works contract' } });
    fireEvent.click(save);
    await waitFor(() =>
      expect(mocked.createScopeItem).toHaveBeenCalledWith('p1', expect.objectContaining({ title: 'Trenching', responsibility: 'excluded' })),
    );
  });

  it('keeps the copy button shut while there is no basis of estimate', async () => {
    mocked.fetchScope.mockResolvedValue(list({ basis: 'none' }));
    renderPanel();
    fireEvent.click(await screen.findByTestId('scope-copy'));
    expect(mocked.copyScopeExclusions).not.toHaveBeenCalled();
  });
});
