// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { stubApi, type ApiCall } from '@/test/stubApi';
import { ApplyToBOQModal } from '../AssemblyEditorPage';

const row = (id: string, ordinal: string, unit: string, parent_id: string | null) => ({
  id,
  boq_id: 'b1',
  ordinal,
  description: `Row ${ordinal}`,
  unit,
  quantity: unit === 'section' ? 0 : 5,
  unit_rate: unit === 'section' ? 0 : 10,
  total: 0,
  parent_id,
  metadata: {},
});

describe('Apply assembly to BOQ dialog', () => {
  let writes: ApiCall[];

  beforeEach(() => {
    localStorage.clear();
    useProjectContextStore.setState({ activeProjectId: 'p1' });
    writes = stubApi({
      'GET /v1/projects/': [{ id: 'p1', name: 'Project' }],
      'GET /v1/boq/boqs/': [{ id: 'b1', name: 'Bill' }],
      'GET /v1/boq/boqs/b1': {
        id: 'b1',
        name: 'Bill',
        positions: [
          row('s1', '01', 'section', null),
          row('s2', '01.10', 'section', 's1'),
          row('l1', '01.10.10', 'm2', 's2'),
          row('l2', '01.10.20', 'm2', 's2'),
        ],
      },
    });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <ApplyToBOQModal assemblyId="a1" assemblyName="Wall" regionalFactors={{ north: '1.2' }} onClose={vi.fn()} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  async function chooseBill() {
    const option = await screen.findByRole('option', { name: 'Bill' });
    fireEvent.change(option.closest('select')!, { target: { value: 'b1' } });
  }

  async function pick(testId: string, text: RegExp) {
    const picker = await screen.findByTestId(testId);
    fireEvent.focus(picker.matches('input') ? picker : within(picker).getByRole('combobox'));
    fireEvent.mouseDown(await screen.findByRole('option', { name: text }));
    fireEvent.click(screen.queryByRole('option', { name: text }) ?? picker);
  }

  const submit = () => fireEvent.submit(document.querySelector('form')!);
  const applied = () => writes.find((w) => w.path === '/v1/assemblies/a1/apply-to-boq/');

  it('sends the chosen section, the line to follow and the region', async () => {
    await chooseBill();
    await pick('assembly-apply-section', /01\.10/);
    await pick('assembly-apply-after', /01\.10\.10/);
    fireEvent.change(screen.getByRole('option', { name: /north/ }).closest('select')!, { target: { value: 'north' } });
    submit();
    await waitFor(() => expect(applied()).toBeTruthy());
    expect(applied()!.body).toEqual({
      boq_id: 'b1',
      quantity: 1,
      parent_id: 's2',
      after_position_id: 'l1',
      region: 'north',
    });
  });

  it('sends no region, section or line when none is chosen', async () => {
    await chooseBill();
    submit();
    await waitFor(() => expect(applied()).toBeTruthy());
    expect(applied()!.body).toEqual({ boq_id: 'b1', quantity: 1 });
  });
});
