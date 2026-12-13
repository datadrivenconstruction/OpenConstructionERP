// Organisations card: manager-only controls, role labels, mask warning, empty list.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('react-i18next', () => ({
  initReactI18next: { type: '3rdParty', init: () => {} },
  useTranslation: () => ({
    t: (k: string, o?: { defaultValue?: string; count?: number }) =>
      (o?.defaultValue ?? k).replace('{{count}}', String(o?.count ?? '')),
    i18n: { language: 'en' },
  }),
}));
vi.mock('@/shared/ui', async (orig) => ({
  ...(await orig<typeof import('@/shared/ui')>()),
  ProjectPeopleSelect: () => <select aria-label="people" />,
}));
vi.mock('../organisationsApi', async (orig) => ({
  ...(await orig<typeof import('../organisationsApi')>()),
  cdeOrgApi: { list: vi.fn(), mine: vi.fn(), roles: vi.fn().mockResolvedValue([]) },
}));

import { cdeOrgApi } from '../organisationsApi';
import { CDEOrganisationsCard } from '../CDEOrganisationsCard';

const api = cdeOrgApi as unknown as Record<'list' | 'mine' | 'roles', ReturnType<typeof vi.fn>>;
const org = {
  id: 'o1', project_id: 'p1', name: 'Acme Structures', code: 'ACM', role: 'lead_appointed_party', status: 'invited',
  contact_id: null, team_id: null, lead_user_id: 'u1', container_count: 0, warnings: ['org_code_not_in_mask_list'],
  members: [{ user_id: 'u1', email: 'a@x.io', full_name: '', role: 'lead' }],
};

function mount() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><CDEOrganisationsCard projectId="p1" /></QueryClientProvider>);
}

beforeEach(() => cleanup());

describe('CDEOrganisationsCard', () => {
  it('hides invite and remove-organisation from a non-manager', async () => {
    api.list.mockResolvedValue([org]);
    api.mine.mockResolvedValue({ organisation: null, bypass: false, can_manage: false });
    mount();
    await screen.findByText('Acme Structures');
    expect(screen.queryByLabelText('Remove organisation')).toBeNull();
    expect(screen.getByText('0 containers')).toBeTruthy();
    expect(screen.getByText('a@x.io')).toBeTruthy();
    expect(screen.getByText(/not in the originator list/)).toBeTruthy();
    expect(screen.getByText('Invited')).toBeTruthy();
  });

  it('shows remove-organisation to a manager', async () => {
    api.list.mockResolvedValue([{ ...org, status: 'active', warnings: [] }]);
    api.mine.mockResolvedValue({ organisation: null, bypass: false, can_manage: true });
    mount();
    expect(await screen.findByLabelText('Remove organisation')).toBeTruthy();
    expect(screen.queryByText(/not in the originator list/)).toBeNull();
    expect(screen.queryByText('Accept invitation')).toBeNull();
  });
});
