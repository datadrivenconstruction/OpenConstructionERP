// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Design speed is stored in km/h and shown, typed and saved in the project's unit. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { StakeoutRequestDetail } from '@/features/setting-out/api';

vi.mock('../PlanCanvas', () => ({ default: () => null }));
vi.mock('../sections/SectionPanel', () => ({ SectionPanel: () => null }));
const getProject = vi.fn();
vi.mock('@/features/projects/api', async (orig) => ({
  ...(await orig<typeof import('@/features/projects/api')>()),
  projectsApi: { get: (...x: unknown[]) => getProject(...x) },
}));

const { AlignmentEditor } = await import('./AlignmentEditor');

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const request = {
  id: 'r1',
  name: 'Road A',
  alignment: {
    name: 'Road A',
    start_chainage: 0,
    design_speed_kmh: 80,
    ips: [
      { name: 'IP0', e: 0, n: 0, radius: 0 },
      { name: 'IP1', e: 100, n: 0, radius: 0 },
    ],
  },
} as unknown as StakeoutRequestDetail;

function mount() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AlignmentEditor projectId="p1" request={request} canWrite />
    </QueryClientProvider>,
  );
}

describe('AlignmentEditor design speed', () => {
  it('shows 50 mph for a stored 80 km/h on an imperial project', async () => {
    getProject.mockResolvedValue({ id: 'p1', metadata: { unit_system: 'imperial' } });
    mount();
    expect(await screen.findByText('Design speed (mph)')).toBeTruthy();
    expect((screen.getByDisplayValue('50') as HTMLInputElement).value).toBe('50');
  });

  it('keeps km/h on a metric project', async () => {
    getProject.mockResolvedValue({ id: 'p1', metadata: { unit_system: 'metric' } });
    mount();
    expect(await screen.findByText('Design speed (km/h)')).toBeTruthy();
    expect(screen.getByDisplayValue('80')).toBeTruthy();
  });
});
