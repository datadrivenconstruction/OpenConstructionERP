// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Lifecycle A4/A5 inputs follow the project's unit system and post litres / km. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const a4 = vi.fn(async (..._args: unknown[]) => ({}));
const a5 = vi.fn(async (..._args: unknown[]) => ({}));
vi.mock('./lifecycleApi', async (orig) => ({
  ...(await orig<typeof import('./lifecycleApi')>()),
  addTransportA4: (...x: unknown[]) => a4(...x),
  addSiteEnergyA5: (...x: unknown[]) => a5(...x),
  getBudget: vi.fn(async () => null),
  getChecks: vi.fn(async () => []),
  getHotspots: vi.fn(async () => []),
}));
vi.mock('./api', async (orig) => ({
  ...(await orig<typeof import('./api')>()),
  listInventories: vi.fn(async () => [{ id: 'inv1' }]),
}));
const getProject = vi.fn();
vi.mock('@/features/projects/api', async (orig) => ({
  ...(await orig<typeof import('@/features/projects/api')>()),
  projectsApi: { get: (...x: unknown[]) => getProject(...x) },
}));

const { LifecyclePanel } = await import('./LifecyclePanels');

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function mount() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <LifecyclePanel projectId="p-us" />
    </QueryClientProvider>,
  );
}

describe('LifecyclePanel units', () => {
  it('takes US gallons and miles on an imperial project and sends litres and km', async () => {
    getProject.mockResolvedValue({ id: 'p-us', metadata: { unit_system: 'imperial' } });
    mount();
    const diesel = await screen.findByPlaceholderText('Diesel, US gallons');
    const dist = screen.getByPlaceholderText('Supplier distance, mi');
    fireEvent.change(diesel, { target: { value: '10' } });
    fireEvent.change(dist, { target: { value: '100' } });
    fireEvent.change(screen.getByPlaceholderText('Mass, kg'), { target: { value: '5' } });
    await waitFor(() => expect((screen.getAllByRole('button', { name: /add line/i })[0] as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getAllByRole('button', { name: /add line/i })[0]!);
    await waitFor(() => expect(a4).toHaveBeenCalled());
    expect((a4.mock.calls[0] as unknown[])[1]).toMatchObject({ distance_km: '160.9' });
    fireEvent.click(screen.getAllByRole('button', { name: /add line/i })[1]!);
    await waitFor(() => expect(a5).toHaveBeenCalled());
    expect((a5.mock.calls[0] as unknown[])[1]).toMatchObject({ fuel_litres: { diesel: '37.9' } });
  });

  it('keeps litres and km on a metric project', async () => {
    getProject.mockResolvedValue({ id: 'p-us', metadata: { unit_system: 'metric' } });
    mount();
    await screen.findByPlaceholderText('Diesel, litres');
    expect(screen.getByPlaceholderText('Supplier distance, km')).toBeTruthy();
  });
});
