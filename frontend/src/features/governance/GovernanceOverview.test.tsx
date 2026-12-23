import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { useAuthStore } from '@/stores/useAuthStore';
import { canViewAuditLog } from '@/features/admin/auditAccess';
import { GovernanceOverview } from './GovernanceOverview';

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: vi.fn().mockResolvedValue([]) };
});

function links(role: string) {
  useAuthStore.setState({ userRole: role, isAuthenticated: true } as never);
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <GovernanceOverview onJump={() => {}} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return screen.getAllByRole('link').map((a) => a.getAttribute('href'));
}

describe('audit log entry points follow what the server allows', () => {
  beforeEach(() => vi.clearAllMocks());

  it('answers admins only', () => {
    expect(canViewAuditLog('admin')).toBe(true);
    for (const role of ['manager', 'editor', 'viewer', null]) expect(canViewAuditLog(role)).toBe(false);
  });

  it('offers a manager the sibling modules without the audit log', () => {
    const hrefs = links('manager');
    expect(hrefs).toContain('/users');
    expect(hrefs).not.toContain('/admin/audit-log');
  });

  it('keeps the audit log link for an admin', () => {
    expect(links('admin')).toContain('/admin/audit-log');
  });
});
