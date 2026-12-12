import { describe, it, expect, vi } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../api', () => ({
  getMeta: vi.fn(() => Promise.resolve({ target_kinds: ['rfi'], step_modes: [], instance_statuses: [] })),
  listRoutes: vi.fn(() => Promise.resolve([])),
  listInstances: vi.fn(() => Promise.reject(new Error('boom'))),
  approvalRoutesKeys: {
    meta: () => ['ar', 'meta'] as const,
    routes: (...a: unknown[]) => ['ar', 'routes', ...a] as const,
    instances: (...a: unknown[]) => ['ar', 'instances', ...a] as const,
  },
}));

import { ApprovalInstancesList } from '../ApprovalInstancesList';

describe('ApprovalInstancesList load failure', () => {
  it('shows a retry card instead of the empty state', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <ApprovalInstancesList />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText(/Couldn.t load this/)).toBeTruthy();
    expect(screen.queryByText('No approval workflows')).toBeNull();
    cleanup();
  });
});
