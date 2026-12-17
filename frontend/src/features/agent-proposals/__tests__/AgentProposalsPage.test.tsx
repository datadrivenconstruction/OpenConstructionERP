import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@/features/erp-chat/actions/api', () => ({
  listChatActions: vi.fn(),
  getChatAction: vi.fn(),
  patchChatAction: vi.fn(),
  applyChatAction: vi.fn(),
  rejectChatAction: vi.fn(),
  applyChatActionsBatch: vi.fn(),
  rejectChatActionsBatch: vi.fn(),
  revertChatAction: vi.fn(),
}));

import * as api from '@/features/erp-chat/actions/api';
import { useChatActionStore } from '@/features/erp-chat/actions';
import { makeAction, renderWithClient } from '@/features/erp-chat/actions/__tests__/fixtures';
import { ApiError } from '@/shared/lib/api';
import AgentProposalsPage from '../AgentProposalsPage';

const counts = (proposed: number) => ({ proposed, applied: 0, rejected: 0, reverted: 0, failed: 0 });
const verified = { grounding: { level: 'verified', claims: [{ field: 'quantity', value: '120', status: 'verified', source: 'sheet A-101' }] }, evidence: [{ kind: 'sheet_text', id: 'd1', page: 2, quote: 'Floor area 120 m2', status: 'verified', url: '/takeoff?doc=d1&page=2' }] };
const flagged = { grounding: { level: 'flagged', claims: [{ field: 'quantity', value: '99', status: 'flagged', source: null }] }, evidence: [] };

function list(items: ReturnType<typeof makeAction>[]) {
  vi.mocked(api.listChatActions).mockResolvedValue({ items, total: items.length, counts: counts(items.length) } as never);
}
const mount = () => renderWithClient(<MemoryRouter><AgentProposalsPage /></MemoryRouter>);

beforeEach(() => {
  useChatActionStore.getState().reset();
  vi.clearAllMocks();
});

describe('AgentProposalsPage', () => {
  it('asks the server for agent proposals only', async () => {
    list([]);
    mount();
    await waitFor(() => expect(api.listChatActions).toHaveBeenCalled());
    expect(vi.mocked(api.listChatActions).mock.calls[0]?.[0]).toMatchObject({ source: 'mcp' });
    expect(await screen.findByText('Nothing is waiting for review')).toBeInTheDocument();
  });

  it('shows an error state with retry', async () => {
    // A 4xx is not retried; a generic error would wait out the 1s+2s backoff and race the findBy timeout.
    vi.mocked(api.listChatActions).mockRejectedValue(new ApiError(400, 'Bad Request', { detail: 'boom' }));
    mount();
    expect(await screen.findByText('The proposals could not be loaded')).toBeInTheDocument();
  });

  it('flags the unsourced row and shows the sources in the detail with an in-app jump', async () => {
    list([makeAction({ id: 'a', source: 'mcp', provenance: verified }), makeAction({ id: 'b', source: 'mcp', provenance: flagged })]);
    mount();
    expect(await screen.findAllByTestId('proposal-row')).toHaveLength(2);
    expect(screen.getAllByTestId('row-flagged')).toHaveLength(1);
    expect(screen.getAllByTestId('row-verified')).toHaveLength(1);
    fireEvent.click(within((await screen.findAllByTestId('proposal-row'))[0]!).getByRole('button'));
    const detail = await screen.findByTestId('proposal-detail');
    expect(within(detail).getByText('Floor area 120 m2')).toBeInTheDocument();
  });

  it('batch approve skips nothing silently and confirms before writing a flagged number', async () => {
    const a = makeAction({ id: 'a', source: 'mcp', provenance: verified });
    const b = makeAction({ id: 'b', source: 'mcp', provenance: flagged });
    list([a, b]);
    vi.mocked(api.applyChatActionsBatch).mockResolvedValue({ items: [{ ...a, status: 'applied' }, { ...b, status: 'applied' }], errors: [] } as never);
    mount();
    await screen.findAllByTestId('proposal-row');
    fireEvent.click(screen.getByTestId('select-all'));
    // select-all leaves the flagged one out
    expect(screen.getByTestId('batch-approve')).toHaveTextContent('1');
    fireEvent.click(screen.getAllByRole('checkbox')[1]!);
    fireEvent.click(screen.getByTestId('batch-approve'));
    expect(api.applyChatActionsBatch).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByRole('button', { name: 'Approve anyway' }));
    await waitFor(() => expect(api.applyChatActionsBatch).toHaveBeenCalledWith(['a', 'b']));
  });

  it('approving a clean proposal applies it directly', async () => {
    const a = makeAction({ id: 'a', source: 'mcp', provenance: verified });
    list([a]);
    vi.mocked(api.applyChatAction).mockResolvedValue({ ...a, status: 'applied' } as never);
    mount();
    fireEvent.click(within((await screen.findAllByTestId('proposal-row'))[0]!).getByRole('button'));
    fireEvent.click(await screen.findByTestId('detail-approve'));
    await waitFor(() => expect(api.applyChatAction).toHaveBeenCalledWith('a'));
  });

  it('keyboard: J moves, X ticks, A approves the focused row', async () => {
    const a = makeAction({ id: 'a', source: 'mcp', provenance: verified });
    const b = makeAction({ id: 'b', source: 'mcp', provenance: verified });
    list([a, b]);
    vi.mocked(api.applyChatAction).mockResolvedValue({ ...b, status: 'applied' } as never);
    mount();
    const rows = await screen.findAllByTestId('proposal-row');
    const first = within(rows[0]!).getByRole('button');
    first.focus();
    fireEvent.keyDown(first, { key: 'j' });
    const second = within(rows[1]!).getByRole('button');
    expect(second).toHaveFocus();
    fireEvent.keyDown(second, { key: 'x' });
    expect(screen.getByTestId('batch-bar')).toBeInTheDocument();
    fireEvent.keyDown(second, { key: 'a' });
    await waitFor(() => expect(api.applyChatAction).toHaveBeenCalledWith('b'));
  });
});
