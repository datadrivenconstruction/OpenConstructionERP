// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Tests for <ApplyActionButton /> - applying a run's BOQ proposals.
//
// Coverage:
//   1. After a successful apply into a BOQ the button stays disabled for that
//      BOQ, so a second click cannot duplicate every line.
//   2. A refused apply shows the server's reason in the error toast.

import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (_key: string, opts?: { defaultValue?: string } & Record<string, unknown>) => {
      if (typeof opts === 'object' && opts && 'defaultValue' in opts) {
        let dv = String(opts.defaultValue ?? '');
        for (const [k, v] of Object.entries(opts)) {
          if (k === 'defaultValue') continue;
          dv = dv.replaceAll(`{{${k}}}`, String(v));
        }
        return dv;
      }
      return _key;
    },
    i18n: { language: 'en' },
  }),
  initReactI18next: { type: '3rdParty', init: () => undefined },
}));

const addToast = vi.fn();
vi.mock('@/stores/useToastStore', () => ({
  useToastStore: (sel: (s: { addToast: typeof addToast }) => unknown) => sel({ addToast }),
}));
vi.mock('@/stores/useProjectContextStore', () => ({
  useProjectContextStore: (sel: (s: { activeProjectId: string }) => unknown) => sel({ activeProjectId: 'p1' }),
}));

const api = vi.hoisted(() => ({
  getRunProposals: vi.fn(),
  listProjectBoqs: vi.fn(),
  applyRunProposals: vi.fn(),
}));
vi.mock('../api', () => ({ aiAgentsApi: api }));

import { ApplyActionButton } from '../components/ApplyActionButton';

function renderButton() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <ApplyActionButton runId="r1" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.getRunProposals.mockResolvedValue({
    run_id: 'r1',
    project_id: 'p1',
    count: 1,
    currencies: ['EUR'],
    mixed_currency: false,
    proposals: [{ description: 'Ground slab', unit: 'm3', qty: 30, unit_rate: '165.00', currency: 'EUR', total: '4950.00' }],
  });
  api.listProjectBoqs.mockResolvedValue([{ id: 'b1', name: 'Main BOQ' }]);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('ApplyActionButton', () => {
  it('cannot apply the same run into the same BOQ twice', async () => {
    api.applyRunProposals.mockResolvedValue({
      run_id: 'r1',
      boq_id: 'b1',
      created: 1,
      skipped: 0,
      currency: 'EUR',
      created_ordinals: ['AI.1'],
      skipped_reasons: [],
    });
    renderButton();
    const button = (await screen.findByRole('button', { name: /Apply to BOQ/ })) as HTMLButtonElement;
    await waitFor(() => expect(button.disabled).toBe(false));
    fireEvent.click(button);
    await waitFor(() => expect(api.applyRunProposals).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(button.disabled).toBe(true));
    fireEvent.click(button);
    expect(api.applyRunProposals).toHaveBeenCalledTimes(1);
  });

  it('shows the server reason when the apply is refused', async () => {
    api.applyRunProposals.mockRejectedValue(new Error('These proposals were already applied to this BOQ.'));
    renderButton();
    const button = (await screen.findByRole('button', { name: /Apply to BOQ/ })) as HTMLButtonElement;
    await waitFor(() => expect(button.disabled).toBe(false));
    fireEvent.click(button);
    await waitFor(() => expect(addToast).toHaveBeenCalled());
    expect(addToast.mock.calls[0]![0]).toMatchObject({
      type: 'error',
      message: 'These proposals were already applied to this BOQ.',
    });
  });
});
