/**
 * The dispatch board against a mocked API: the empty board invites the first
 * column, and a failed load is a failure card with a retry, never "No columns".
 */
import type { ReactNode } from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { DispatchPage } from './DispatchPage';

const { apiGetMock } = vi.hoisted(() => ({ apiGetMock: vi.fn() }));

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: apiGetMock, apiPost: vi.fn(), apiPut: vi.fn(), apiPatch: vi.fn(), apiDelete: vi.fn() };
});

const BOARD = { day: '2026-12-21', locations: [], placements: [], conflicts: [], pending_moves: [] };

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  apiGetMock.mockReset();
});

describe('DispatchPage', () => {
  it('invites the first column on an empty board', async () => {
    apiGetMock.mockImplementation((path: string) =>
      Promise.resolve(path.includes('/board') ? BOARD : path.includes('/cards') ? { items: [], total: 0, limit: 50, offset: 0 } : {}),
    );
    wrap(<DispatchPage />);
    expect(await screen.findByText('No columns yet')).toBeInTheDocument();
  });

  it('shows a failure card instead of "No columns yet" when the board cannot load', async () => {
    let fail = true;
    apiGetMock.mockImplementation((path: string) => {
      if (path.includes('/board')) return fail ? Promise.reject(new Error('boom')) : Promise.resolve(BOARD);
      if (path.includes('/cards')) return Promise.resolve({ items: [], total: 0, limit: 50, offset: 0 });
      return Promise.resolve({});
    });
    wrap(<DispatchPage />);
    const retry = await screen.findByRole('button', { name: /retry/i });
    expect(screen.queryByText('No columns yet')).toBeNull();
    fail = false;
    fireEvent.click(retry);
    expect(await screen.findByText('No columns yet')).toBeInTheDocument();
  });
});
