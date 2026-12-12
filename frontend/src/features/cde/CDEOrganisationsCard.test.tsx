import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { CDEOrganisationsCard } from './CDEOrganisationsCard';
import type { ProjectOrganisation } from './organisationsApi';

const state = vi.hoisted(() => ({ canManage: false, org: null as unknown }));

vi.mock('@/shared/ui', async () => {
  const actual = await vi.importActual<Record<string, unknown>>('@/shared/ui');
  return { ...actual, ProjectPeopleSelect: () => <div data-testid="people" /> };
});
vi.mock('./organisationsApi', async () => {
  const actual = await vi.importActual<Record<string, unknown>>('./organisationsApi');
  return {
    ...actual,
    cdeOrgApi: {
      list: () => Promise.resolve([state.org]),
      mine: () => Promise.resolve({ organisation: null, bypass: false, can_manage: state.canManage }),
      roles: () => Promise.resolve([]),
    },
  };
});

const baseOrg: ProjectOrganisation = {
  id: 'o1', project_id: 'p1', name: 'Acme', code: 'ACM', role: 'appointed_party', status: 'active',
  contact_id: null, team_id: null, lead_user_id: null, container_count: 0, warnings: [],
  members: [{ user_id: 'u1', email: 'a@b.c', full_name: 'Ann', role: 'member' }],
};

function renderCard() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><CDEOrganisationsCard projectId="p1" /></QueryClientProvider>);
}

describe('CDEOrganisationsCard member buttons', () => {
  beforeEach(() => { state.canManage = false; });

  it('hides Assign and Remove member when the server says the user cannot manage members', async () => {
    state.org = { ...baseOrg, can_manage_members: false };
    renderCard();
    await screen.findByText('Acme');
    expect(screen.queryByText('Assign')).toBeNull();
    expect(screen.queryByLabelText('Remove from organisation')).toBeNull();
  });

  it('shows them for an org lead who is not a project manager', async () => {
    state.org = { ...baseOrg, can_manage_members: true };
    renderCard();
    await screen.findByText('Acme');
    expect(screen.getByText('Assign')).toBeTruthy();
    expect(screen.getByLabelText('Remove from organisation')).toBeTruthy();
  });
});
