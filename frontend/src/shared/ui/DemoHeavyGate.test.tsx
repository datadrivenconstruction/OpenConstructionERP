// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { Suspense } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { apiGet } from '@/shared/lib/api';
import { heavyAllowedNow, resetHeavyStatus } from '@/shared/lib/demoHeavy';
import { preloadRouteOnHover } from '@/shared/lib/routePreload';
import { heavyLazy } from './DemoHeavyGate';

vi.mock('@/shared/lib/api', () => ({ apiGet: vi.fn() }));
const api = vi.mocked(apiGet);

function mount(status: Promise<unknown>) {
  api.mockReturnValue(status as never);
  const chunk = vi.fn(async () => ({ default: () => <div data-testid="heavy-child">3D</div> }));
  const Heavy = heavyLazy(chunk);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Suspense fallback={null}>
        <Heavy />
      </Suspense>
    </QueryClientProvider>,
  );
  return chunk;
}

describe('heavyLazy', () => {
  beforeEach(() => resetHeavyStatus());
  afterEach(() => vi.clearAllMocks());

  it('shows the install notice and never fetches the chunk on the demo', async () => {
    const chunk = mount(Promise.resolve({ demo_mode: true, demo_heavy_disabled: true }));
    const link = await screen.findByTestId('demo-heavy-download');
    expect(link.getAttribute('href')).toBe('https://openconstructionerp.com/download');
    expect(screen.queryByTestId('heavy-child')).toBeNull();
    expect(chunk).not.toHaveBeenCalled();
    expect(heavyAllowedNow()).toBe(false);
  });

  it('does not fetch the chunk while the status is still on its way', () => {
    const chunk = mount(new Promise(() => {}));
    expect(screen.getByTestId('demo-heavy-pending')).toBeTruthy();
    expect(chunk).not.toHaveBeenCalled();
  });

  it('loads the feature where heavy features are on', async () => {
    const chunk = mount(Promise.resolve({ demo_mode: false, demo_heavy_disabled: false }));
    expect(await screen.findByTestId('heavy-child')).toBeTruthy();
    expect(chunk).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId('demo-heavy-notice')).toBeNull();
  });

  it('skips hover preload of 3D pages until heavy features are known to be on', () => {
    vi.useFakeTimers();
    const spy = vi.spyOn(globalThis, 'setTimeout');
    preloadRouteOnHover('/bim');
    expect(spy).not.toHaveBeenCalled();
    spy.mockRestore();
    vi.useRealTimers();
  });

  it('marks the design editor route heavy so ModuleRoutes gates it', async () => {
    const { manifest } = await import('@/modules/design/manifest');
    const heavy = manifest.routes.filter((r) => r.heavy).map((r) => r.path);
    expect(heavy).toEqual(['/design/editor']);
  });
});
