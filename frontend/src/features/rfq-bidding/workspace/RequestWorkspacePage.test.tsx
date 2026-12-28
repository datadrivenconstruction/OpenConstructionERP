// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { ApiError } from '@/shared/lib/api';
import { useAuthStore } from '@/stores/useAuthStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';

const api = vi.hoisted(() => ({ fetchWorkspace: vi.fn(), saveWorkspace: vi.fn(), fetchProjectBoqs: vi.fn() }));
vi.mock('./api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api')>()),
  fetchWorkspace: api.fetchWorkspace,
  saveWorkspace: api.saveWorkspace,
}));
vi.mock('../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../api')>()),
  fetchProjectBoqs: api.fetchProjectBoqs,
}));

import type { WorkspaceNode } from './api';
import { RequestWorkspacePage } from './RequestWorkspacePage';

const line = (id: string, description: string, total: string): WorkspaceNode => ({
  id,
  parent_id: 's1',
  ordinal: id,
  description,
  is_line: true,
  requestable: true,
  unit: 'm2',
  quantity: '50',
  total,
});

function open(role = 'editor', path = '/tenders/workspace') {
  useAuthStore.setState({ userRole: role });
  useProjectContextStore.setState({ activeProjectId: 'p1', activeProjectName: 'North' });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <RequestWorkspacePage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const drafts = () => screen.getAllByTestId(/^draft-(?!new)/);
const saveButton = () => screen.getByRole('button', { name: /Create all requests/ });

beforeEach(() => {
  sessionStorage.clear();
  api.fetchProjectBoqs.mockReset().mockResolvedValue([{ id: 'b1', name: 'Bill' }]);
  api.saveWorkspace.mockReset().mockResolvedValue({ created: [{ client_id: 'x', kind: 'rfq', id: 'r9', title: 'Shell' }] });
  api.fetchWorkspace.mockReset().mockResolvedValue({
    boq_id: 'b1',
    boq_name: 'Bill',
    project_id: 'p1',
    currency: 'EUR',
    requests: [{ kind: 'rfq', id: 'r1', title: 'RFQ-1 Doors', status: 'draft' }],
    nodes: [
      { id: 's1', ordinal: '1', description: 'Shell', is_line: false },
      line('1.1', 'Paint', '600.00'),
      { ...line('1.2', 'Doors', '400.00'), requested: '50', requested_by: [0] },
      {
        ...line('1.3', 'Slab', '1000.00'),
        components: [
          { key: 'con', name: 'Concrete', category: 'material', unit: 'm3', norm: '1', quantity: '50', cost: '60' },
          { key: 'crew', name: 'Crew', category: 'labor', unit: 'h', norm: '2', quantity: '100', cost: '40' },
        ],
      },
    ],
  });
});

describe('RequestWorkspacePage', () => {
  it('adds a section with the keyboard, leaves out what is requested, and creates every draft at once', async () => {
    open();
    const tree = await screen.findByRole('tree');
    expect(screen.getByText('20.0 %')).toBeInTheDocument();
    fireEvent.focus(tree);
    fireEvent.keyDown(tree, { key: 'Enter' });
    expect(await screen.findByText('100.0 %')).toBeInTheDocument();
    expect(within(drafts()[0]!).getByLabelText('Title')).toHaveValue('Shell');

    fireEvent.click(saveButton());
    await waitFor(() => expect(api.saveWorkspace).toHaveBeenCalled());
    const [boqId, payload, accepted] = api.saveWorkspace.mock.calls[0]!;
    expect([boqId, payload.length, accepted]).toEqual(['b1', 1, false]);
    expect(payload[0].lines.map((l: { portions: unknown[] }) => l.portions)).toEqual([
      [{ position_id: '1.1', quantity: '50' }],
      [{ position_id: '1.3', quantity: '50' }],
    ]);
    expect(await screen.findByRole('link', { name: 'Shell' })).toHaveAttribute('href', '/tenders/edit/rfq?rfq=r9');
  });

  it('warns about a line requested twice and saves only once that is accepted', async () => {
    open();
    const row = await screen.findByTestId('tree-row-n:1.2');
    fireEvent.click(within(row).getByRole('button', { name: /Add to/, hidden: true }));
    expect(await within(drafts()[0]!).findByText(/Requested in total: 100/)).toBeInTheDocument();
    expect(saveButton()).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/Request it anyway/));
    expect(saveButton()).toBeEnabled();
    fireEvent.click(saveButton());
    await waitFor(() => expect(api.saveWorkspace.mock.calls[0]![2]).toBe(true));
  });

  it('adds a selection of rows to the active request', async () => {
    open();
    await screen.findByRole('tree');
    fireEvent.click(screen.getByRole('checkbox', { name: '1.1 Paint' }));
    fireEvent.click(screen.getByRole('checkbox', { name: '1.3 Slab' }));
    fireEvent.click(screen.getByRole('button', { name: 'New request' }));
    fireEvent.click(screen.getByRole('button', { name: 'Add to Request 2' }));
    expect(within(drafts()[1]!).getByText('1.1 Paint')).toBeInTheDocument();
    expect(within(drafts()[1]!).getByText('1.3 Slab')).toBeInTheDocument();
    expect(within(drafts()[0]!).queryByText('1.1 Paint')).not.toBeInTheDocument();
  });

  it('shows and adds only the kind of resource it was opened for', async () => {
    open('editor', '/tenders/workspace?kind=labor');
    await screen.findByRole('tree');
    expect(screen.queryByText('1.1 Paint')).not.toBeInTheDocument();
    const row = await screen.findByTestId('tree-row-n:1.3');
    fireEvent.click(within(row).getByRole('button', { name: /Add to/, hidden: true }));
    expect(within(drafts()[0]!).getByText('Crew')).toBeInTheDocument();
    expect(within(drafts()[0]!).queryByText('Concrete')).not.toBeInTheDocument();
  });

  it('keeps the drafts and reads the bill again when somebody was faster', async () => {
    api.saveWorkspace.mockRejectedValue(new ApiError(409, 'Conflict', { detail: { code: 'requested_twice', items: [] } }));
    open();
    const row = await screen.findByTestId('tree-row-n:1.1');
    fireEvent.click(within(row).getByRole('button', { name: /Add to/, hidden: true }));
    fireEvent.click(saveButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('Nothing was created');
    await waitFor(() => expect(api.fetchWorkspace).toHaveBeenCalledTimes(2));
    expect(within(drafts()[0]!).getByText('1.1 Paint')).toBeInTheDocument();
  });

  it('names the draft the server refused', async () => {
    const detail = { code: 'draft_refused', draft: 'x', title: 'Paint works', message: 'A contact is not available.' };
    api.saveWorkspace.mockRejectedValue(new ApiError(422, 'Unprocessable', { detail }));
    open();
    const row = await screen.findByTestId('tree-row-n:1.1');
    fireEvent.click(within(row).getByRole('button', { name: /Add to/, hidden: true }));
    fireEvent.click(saveButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('Paint works: A contact is not available.');
    expect(within(drafts()[0]!).getByText('1.1 Paint')).toBeInTheDocument();
  });

  it('shows a viewer the coverage without the drafts', async () => {
    open('viewer');
    await screen.findByRole('tree');
    expect(screen.queryByRole('button', { name: /Create all requests/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Add to/, hidden: true })).not.toBeInTheDocument();
  });
});
