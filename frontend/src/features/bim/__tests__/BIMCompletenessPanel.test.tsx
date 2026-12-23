// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const navigate = vi.fn();
vi.mock('react-router-dom', () => ({ useNavigate: () => navigate }));
vi.mock('../api', () => ({ fetchBIMCompleteness: vi.fn() }));

import { fetchBIMCompleteness } from '../api';
import { BIMCompletenessPanel } from '../BIMCompletenessPanel';
import { rulesTabFromParams } from '../quantityRuleLinks';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const report = {
  project_id: 'p1',
  elements: {
    total: 3,
    unlinked: 1,
    coverage_pct: 66.7,
    models: [
      {
        model_id: 'm1',
        name: 'Tower',
        version: '1',
        element_total: 3,
        unlinked_total: 1,
        unlinked_by_type: [{ element_type: 'Door', count: 1 }],
        unlinked_elements: [{ id: 'e1', stable_id: 'S2', name: 'Door 1', element_type: 'Door' }],
      },
    ],
  },
  positions: {
    total: 2,
    unlinked: 1,
    coverage_pct: 50,
    items: [{ id: 'pos1', boq_id: 'b1', ordinal: '02', description: 'Slab', unit: 'm3' }],
  },
};

function mount() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <BIMCompletenessPanel projectId="p1" />
    </QueryClientProvider>,
  );
}

describe('BIMCompletenessPanel', () => {
  it('shows both directions and opens the element and the position', async () => {
    vi.mocked(fetchBIMCompleteness).mockResolvedValue(report);
    mount();
    expect(await screen.findByText(/Door 1/)).toBeTruthy();
    expect(screen.getByText('66.7%')).toBeTruthy();
    expect(screen.getByText('50%')).toBeTruthy();
    fireEvent.click(screen.getByText('Show in viewer'));
    expect(navigate).toHaveBeenCalledWith('/projects/p1/bim/m1?element=e1');
    fireEvent.click(screen.getByText('Open position'));
    expect(navigate).toHaveBeenCalledWith('/boq/b1?highlight=pos1');
    fireEvent.click(screen.getByText('Link elements'));
    expect(navigate.mock.calls.at(-1)?.[0]).toContain('link_position=pos1');
  });

  it('says so when nothing is missing', async () => {
    vi.mocked(fetchBIMCompleteness).mockResolvedValue({
      ...report,
      elements: { ...report.elements, unlinked: 0, coverage_pct: 100, models: [] },
      positions: { total: 1, unlinked: 0, coverage_pct: 100, items: [] },
    });
    mount();
    expect(await screen.findByText('Every element is linked to a position.')).toBeTruthy();
    expect(screen.getByText('Every position is linked to elements.')).toBeTruthy();
  });

  it('is a tab of the rules page', () => {
    const avail = { requirements: false, ruleLibrary: false };
    expect(rulesTabFromParams(new URLSearchParams('tab=completeness'), avail)).toBe('completeness');
  });
});
