import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const perm = vi.hoisted(() => ({ canList: true }));
const apiGet = vi.hoisted(() => vi.fn());
const listRoster = vi.hoisted(() => vi.fn());

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (_k: string, d?: unknown) => (typeof d === 'string' ? d : ((d as { defaultValue?: string })?.defaultValue ?? _k)),
  }),
  initReactI18next: { type: '3rdParty', init: () => {} },
}));
vi.mock('@/shared/lib/permissionGates', () => ({ useHasPermission: () => perm.canList }));
vi.mock('@/shared/lib/api', () => ({ apiGet }));
vi.mock('@/features/teams/api', () => ({ listRoster }));

import { ProjectPeopleSelect } from './ProjectPeopleSelect';

const user = (id: string, name: string) => ({ id, email: `${id}@x.io`, full_name: name, role: 'editor', is_active: true });

function setup(projectId: string, onChange = vi.fn()) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ProjectPeopleSelect projectId={projectId} value="" onChange={onChange} placeholder="Pick" />
    </QueryClientProvider>,
  );
  fireEvent.focus(screen.getByPlaceholderText('Pick'));
  return onChange;
}

beforeEach(() => {
  perm.canList = true;
  apiGet.mockReset().mockResolvedValue([user('u1', 'Anna Technician'), user('u2', 'Boris')]);
  listRoster.mockReset();
});

describe('ProjectPeopleSelect with no project (equipment work orders)', () => {
  it('offers the workspace and never reads a roster', async () => {
    const onChange = setup('');
    const anna = await screen.findByText('Anna Technician');
    expect(screen.getByText('Everyone in this workspace')).toBeTruthy();
    fireEvent.click(anna);
    expect(onChange).toHaveBeenCalledWith('u1', 'Anna Technician');
    expect(listRoster).not.toHaveBeenCalled();
  });

  it('offers nobody without the users.list permission', async () => {
    perm.canList = false;
    setup('');
    expect(await screen.findByText('Nobody matches that search')).toBeTruthy();
    expect(apiGet).not.toHaveBeenCalled();
  });
});

describe('ProjectPeopleSelect with a project roster (qms, clash)', () => {
  it('returns the account user_id, not the roster line id, and disables people without a login', async () => {
    listRoster.mockResolvedValue({
      items: [
        { id: 'r1', user_id: 'u9', display_name: 'Clara', is_active: true, user_is_inactive: false, company_name: 'Acme' },
        { id: 'r2', user_id: null, display_name: 'Dmitri', is_active: true, user_is_inactive: false },
        { id: 'r3', user_id: 'u8', display_name: 'Gone', is_active: false, user_is_inactive: false },
      ],
    });
    const onChange = setup('p1');
    const dmitri = (await screen.findByText('Dmitri')).closest('button')!;
    expect(dmitri.disabled).toBe(true);
    expect(screen.queryByText('Gone')).toBeNull();
    fireEvent.click(dmitri);
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Clara'));
    expect(onChange).toHaveBeenCalledWith('u9', 'Clara');
  });

  it('falls back to the workspace when nobody on the roster can sign in', async () => {
    listRoster.mockResolvedValue({
      items: [{ id: 'r2', user_id: null, display_name: 'Dmitri', is_active: true, user_is_inactive: false }],
    });
    setup('p1');
    await waitFor(() => expect(screen.getByText('Everyone in this workspace')).toBeTruthy());
    expect(await screen.findByText('Boris')).toBeTruthy();
  });
});
