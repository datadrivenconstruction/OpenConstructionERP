// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The estimate tools strip of the BOQ editor: pricing mode of the selected line, client view,
// layouts, measurement sync and a tender package from the selected lines.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const tools = vi.hoisted(() => ({
  layouts: vi.fn(),
  clientView: vi.fn(),
  syncMeasurementLinks: vi.fn(),
  setPricingMode: vi.fn(),
  applyLayout: vi.fn(),
  saveLayout: vi.fn(),
}));
const round = vi.hoisted(() => ({ createFromPositions: vi.fn() }));

vi.mock('./estimateToolsApi', async () => {
  const actual = await vi.importActual<typeof import('./estimateToolsApi')>('./estimateToolsApi');
  return { ...actual, estimateToolsApi: { ...actual.estimateToolsApi, ...tools } };
});
vi.mock('@/features/tendering/priceRoundApi', async () => {
  const actual = await vi.importActual<typeof import('@/features/tendering/priceRoundApi')>(
    '@/features/tendering/priceRoundApi',
  );
  return { ...actual, priceRoundApi: { ...actual.priceRoundApi, ...round } };
});

import { useToastStore } from '@/stores/useToastStore';
import { EstimateToolsBar } from './EstimateToolsBar';

const POSITIONS = [
  { id: 'p1', unit: 'm2', unit_rate: '40', metadata: { resources: [{ name: 'Crew', type: 'labor' }] } },
  { id: 'p2', unit: 'm3', unit_rate: '90', metadata: {} },
];

function mount(selectedIds: string[], readOnly = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <EstimateToolsBar
        boqId="b1"
        boqName="Driveway"
        projectId="pr1"
        positions={POSITIONS}
        selectedIds={selectedIds}
        readOnly={readOnly}
      />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  Object.values(tools).forEach((m) => m.mockReset());
  round.createFromPositions.mockReset();
  tools.layouts.mockResolvedValue({
    items: [{ id: 'l1', name: 'Landscape columns', description: '', shared: false, owner_id: 'u', columns: [] }],
    total: 1,
    offset: 0,
    limit: 100,
  });
});
afterEach(cleanup);

describe('EstimateToolsBar', () => {
  it('stays closed until opened, then offers the pricing mode of the one selected line', () => {
    mount(['p1']);
    expect(screen.queryByTestId('pricing-mode-switch')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /estimate tools/i }));

    expect(screen.getByTestId('pricing-mode-switch')).toBeTruthy();
  });

  it('shows no pricing mode for a locked bill or for a selection of several lines', () => {
    mount(['p1', 'p2']);
    fireEvent.click(screen.getByRole('button', { name: /estimate tools/i }));
    expect(screen.queryByTestId('pricing-mode-switch')).toBeNull();
  });

  it('shows the client view without hours or resource columns', async () => {
    tools.clientView.mockResolvedValue({
      boq_id: 'b1',
      name: 'Driveway',
      positions: [
        { id: 'p1', parent_id: null, ordinal: '01', description: 'Paving', unit: 'm2', quantity: '10', unit_rate: '40', total: '400', is_section: false },
      ],
    });
    mount([]);
    fireEvent.click(screen.getByRole('button', { name: /estimate tools/i }));
    fireEvent.click(screen.getByRole('button', { name: /client view/i }));

    const view = await screen.findByTestId('client-view');
    await waitFor(() => expect(view.textContent).toContain('Paving'));
    expect(view.textContent).toContain('400');
    const table = view.querySelector('table');
    expect(table?.textContent?.toLowerCase()).not.toMatch(/hour|resource/);
  });

  it('makes a package from the selected lines only', async () => {
    round.createFromPositions.mockResolvedValue({ id: 'pk1', name: 'Driveway' });
    mount(['p1', 'p2']);
    fireEvent.click(screen.getByRole('button', { name: /estimate tools/i }));
    fireEvent.click(screen.getByRole('button', { name: /package from selected lines/i }));

    await waitFor(() =>
      expect(round.createFromPositions).toHaveBeenCalledWith({
        project_id: 'pr1',
        boq_id: 'b1',
        package_name: 'Driveway',
        position_ids: ['p1', 'p2'],
      }),
    );
  });

  it('cannot make a package from an empty selection', () => {
    mount([]);
    fireEvent.click(screen.getByRole('button', { name: /estimate tools/i }));
    expect((screen.getByRole('button', { name: /package from selected lines/i }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('updates quantities from linked measurements', async () => {
    tools.syncMeasurementLinks.mockResolvedValue({ counts: {}, changed: [{ position_id: 'p1', old_quantity: '1', new_quantity: '2' }] });
    mount([]);
    fireEvent.click(screen.getByRole('button', { name: /estimate tools/i }));
    fireEvent.click(screen.getByRole('button', { name: /update from measurements/i }));

    await waitFor(() => expect(tools.syncMeasurementLinks).toHaveBeenCalledWith('b1'));
  });

  it('names the linked lines it had to leave alone', async () => {
    tools.syncMeasurementLinks.mockResolvedValue({
      counts: { skipped_no_value: 1 },
      changed: [],
      skipped: [{ position_id: 'p1', ordinal: '01.20', outcome: 'skipped_no_value', unit: 'm2', measurement_id: 'm1' }],
    });
    mount([]);
    fireEvent.click(screen.getByRole('button', { name: /estimate tools/i }));
    fireEvent.click(screen.getByRole('button', { name: /update from measurements/i }));

    await waitFor(() =>
      expect(useToastStore.getState().toasts.at(-1)).toMatchObject({
        type: 'warning',
        message: '01.20: The linked measurement has no quantity yet',
      }),
    );
  });

  it('applies a saved layout to this bill', async () => {
    tools.applyLayout.mockResolvedValue({ columns: [], added: [], kept: [] });
    mount([]);
    fireEvent.click(screen.getByRole('button', { name: /estimate tools/i }));
    const select = await screen.findByRole('combobox');
    await screen.findByRole('option', { name: 'Landscape columns' });
    fireEvent.change(select, { target: { value: 'l1' } });
    fireEvent.click(screen.getByRole('button', { name: /^apply$/i }));

    await waitFor(() => expect(tools.applyLayout).toHaveBeenCalledWith('l1', { boq_id: 'b1' }));
  });
});
