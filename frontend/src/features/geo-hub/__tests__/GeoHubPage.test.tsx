import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const downloadSpy = vi.fn();
vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, triggerDownload: (...a: unknown[]) => downloadSpy(...a) };
});
vi.mock('../api', () => ({
  fetchAnchoredProjects: vi.fn(async () => [
    {
      project_id: 'p1',
      project_name: 'Tower',
      anchor_id: 'a1',
      lat: '52.52',
      lon: '13.405',
      alt: '0',
      region_code: 'DE',
      address: 'Berlin',
    },
  ]),
  bulkAutoAnchorFromAddress: vi.fn(),
}));
vi.mock('../MapLibreViewer', () => ({
  MapLibreViewer: ({ overlay }: { overlay?: React.ReactNode }) => <div>{overlay}</div>,
}));
vi.mock('../OverlaySidebar', () => ({ OverlaySidebar: () => null }));
vi.mock('../AddressAutocomplete', () => ({ AddressAutocomplete: () => null }));

import GeoHubPage from '../GeoHubPage';

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <GeoHubPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('GeoHubPage', () => {
  beforeEach(() => {
    localStorage.clear();
    downloadSpy.mockClear();
  });
  afterEach(cleanup);

  it('renders without the beta banner', async () => {
    renderPage();
    await screen.findByText('Tower');
    expect(screen.queryByTestId('beta-banner-geo-hub')).toBeNull();
  });

  it('exports the anchored projects as CSV from the rail', async () => {
    renderPage();
    const btn = await screen.findByTestId('geo-rail-export');
    await userEvent.click(btn);
    await waitFor(() => expect(downloadSpy).toHaveBeenCalledTimes(1));
    const [blob, name] = downloadSpy.mock.calls[0] as [Blob, string];
    expect(name).toBe('geo-hub-projects.csv');
    expect(await blob.text()).toContain('p1,Tower,52.52,13.405');
  });
});
