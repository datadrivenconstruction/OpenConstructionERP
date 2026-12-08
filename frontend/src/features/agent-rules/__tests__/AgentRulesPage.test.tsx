// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../api', () => ({
  agentRulesApi: {
    catalog: vi.fn(),
    list: vi.fn(),
    create: vi.fn(),
    update: vi.fn(),
    setEnabled: vi.fn(),
    remove: vi.fn(),
    versions: vi.fn(),
    restore: vi.fn(),
    run: vi.fn(),
    runs: vi.fn(),
    run_detail: vi.fn(),
    rollback: vi.fn(),
  },
}));

import { agentRulesApi } from '../api';
import type { Rule, Run } from '../api';
import { renderWithClient } from '@/features/erp-chat/actions/__tests__/fixtures';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { AgentRulesPage } from '../AgentRulesPage';
import { CATALOG } from './fixtures';

const api = vi.mocked(agentRulesApi);
const TEMPLATE_DEF = {
  trigger: { type: 'schedule' as const, cron: '0 8 * * *' },
  source: 'rfis',
  match: 'all' as const,
  conditions: [{ field: 'days_overdue', op: 'gt', value: 0 }],
  actions: [{ tool: 'propose_create_task', args: { title: 'Chase {{rfi_number}}' } }],
};
const catalog = {
  ...CATALOG,
  templates: [{ key: 'rfi_overdue', name: 'Overdue RFIs', description: 'Chase overdue RFIs.', icon: 'clock', definition: TEMPLATE_DEF }],
};
const rule: Rule = {
  id: 'r1', project_id: 'p1', name: 'Overdue RFIs', description: '', template_key: 'rfi_overdue', enabled: false, version: 1,
  definition: TEMPLATE_DEF, trigger_type: 'schedule', trigger_event: null, next_run_at: null, last_run_at: null,
  created_at: '2026-12-08T10:00:00Z', updated_at: '2026-12-08T10:00:00Z',
};
const dryRun: Run = {
  id: 'run1', rule_id: 'r1', version: 1, mode: 'dry_run', trigger: 'manual', status: 'ok', window_days: 30, scanned: 2, matched: 1,
  proposed: 1, skipped: 0, error: null, created_at: '2026-12-08T10:00:00Z', finished_at: null, actions: [],
  results: [{
    entity_id: 'e1', label: 'RFI-7 Slab', link: '/rfi?open=e1',
    conditions: [{ field: 'days_overdue', op: 'gt', expected: 0, seen: 4, held: true }],
    proposals: [{ tool: 'propose_create_task', args: { title: 'Chase RFI-7' }, outcome: 'would_propose' }],
  }],
};

const mount = () => renderWithClient(<MemoryRouter><AgentRulesPage /></MemoryRouter>);

beforeEach(() => {
  vi.clearAllMocks();
  useProjectContextStore.setState({ activeProjectId: 'p1' } as never);
  api.catalog.mockResolvedValue(catalog as never);
});

describe('AgentRulesPage', () => {
  it('offers the templates when the project has no rules and creates from one', async () => {
    api.list.mockResolvedValue([]);
    api.create.mockResolvedValue(rule);
    mount();
    fireEvent.click(await screen.findByRole('button', { name: /Overdue RFIs/ }));
    await waitFor(() => expect(api.create).toHaveBeenCalledWith(expect.objectContaining({ project_id: 'p1', template_key: 'rfi_overdue' })));
  });

  it('reads the rule as steps, blocks saving a broken rule, and dry-runs with the window', async () => {
    api.list.mockResolvedValue([rule]);
    api.run.mockResolvedValue(dryRun);
    mount();
    fireEvent.click(await screen.findByRole('button', { name: /Overdue RFIs.*Every day at 08:00/ }));
    expect(await screen.findByText('Every day at 08:00', { selector: 'p' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('radio', { name: '90 days' }));
    fireEvent.click(screen.getByRole('button', { name: 'Dry run' }));
    await waitFor(() => expect(api.run).toHaveBeenCalledWith('r1', { dry_run: true, window_days: 90 }));
    expect(await screen.findByText('1 matched, 1 would propose')).toBeInTheDocument();
    expect(screen.getByText('Would propose')).toBeInTheDocument();

    const title = screen.getByLabelText(/^title/i);
    fireEvent.change(title, { target: { value: '' } });
    expect(screen.getByText('1 thing(s) to fix')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save new version' })).toBeDisabled();
    fireEvent.change(title, { target: { value: 'Ping {{rfi_number}}' } });
    expect(within(title.parentElement!).getByText('→ Ping {{rfi_number}}')).toBeInTheDocument();
  });

  it('shows why a refused run was refused', async () => {
    api.list.mockResolvedValue([rule]);
    api.runs.mockResolvedValue([{ ...dryRun, id: 'run2', mode: 'live', status: 'refused', results: [], error: { code: 'forbidden', message: 'You need permission to manage agent rules.', params: { permission: 'agent_rules.manage' } } }]);
    api.run_detail.mockResolvedValue({ ...dryRun, id: 'run2', mode: 'live', status: 'refused', results: [], error: { code: 'forbidden', message: 'You need permission to manage agent rules.', params: { permission: 'agent_rules.manage' } } });
    mount();
    fireEvent.click(await screen.findByRole('button', { name: /Overdue RFIs.*Every day/ }));
    fireEvent.click(screen.getByRole('tab', { name: /Runs/ }));
    fireEvent.click(await screen.findByRole('button', { name: /Refused/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Missing permission: agent_rules.manage');
  });
});
