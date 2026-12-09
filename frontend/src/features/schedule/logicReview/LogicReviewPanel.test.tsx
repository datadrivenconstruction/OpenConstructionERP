import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import type { ReactNode } from 'react';
import type { LogicCheckResult } from './api';

const fetchLogicCheck = vi.fn();
const proposeLogicLink = vi.fn();
const listSchedules = vi.fn();
vi.mock('./api', () => ({
  fetchLogicCheck: (...a: unknown[]) => fetchLogicCheck(...a),
  proposeLogicLink: (...a: unknown[]) => proposeLogicLink(...a),
}));
vi.mock('../api', () => ({ scheduleApi: { listSchedules: (...a: unknown[]) => listSchedules(...a) } }));
const getChatAction = vi.fn();
vi.mock('@/features/erp-chat/actions/api', () => ({ getChatAction: (...a: unknown[]) => getChatAction(...a) }));
vi.mock('@/features/erp-chat/actions', () => ({ ActionProposalCard: () => <div>proposal card</div> }));

import { LogicReviewPanel, LOGIC_REVIEW_DOCK_CLASS, focusElementIds } from './LogicReviewPanel';

const RESULT: LogicCheckResult = {
  schedule_id: 's1',
  model_version_id: 'm1',
  total_findings: 2,
  truncated: false,
  skipped_elements: 0,
  elements: 10,
  linked_elements: 8,
  elapsed_ms: 3,
  rooms: [
    { room: 'Room 101', conflicts: 1, missing: 0 },
    { room: 'L2', conflicts: 0, missing: 1 },
  ],
  findings: [
    {
      key: 'w>p@Room 101',
      kind: 'sequence_conflict',
      rule: 'penetrates',
      room: 'Room 101',
      predecessor_activity_id: 'w',
      successor_activity_id: 'p',
      predecessor_activity_name: 'Walls L1',
      successor_activity_name: 'Pipes L1',
      predecessor_finish: '2027-03-20',
      successor_start: '2027-03-10',
      days_early: 11,
      confidence: 0.7,
      element_pairs: 3,
      examples: [['e-wall', 'e-pipe']],
    },
    {
      key: 's>w@L2',
      kind: 'missing_logic',
      rule: 'supports',
      room: 'L2',
      predecessor_activity_id: 's',
      successor_activity_id: 'w2',
      predecessor_activity_name: 'Slab L2',
      successor_activity_name: 'Walls L2',
      predecessor_finish: '2027-02-01',
      successor_start: '2027-02-02',
      days_early: 0,
      confidence: 0.8,
      element_pairs: 1,
      examples: [['e-slab', 'e-wall2']],
    },
  ],
};

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  fetchLogicCheck.mockReset();
  proposeLogicLink.mockReset();
  listSchedules.mockReset();
  getChatAction.mockReset();
  getChatAction.mockImplementation(() => new Promise(() => {}));
  listSchedules.mockResolvedValue({ items: [{ id: 's1', name: 'Main' }], total: 1 });
});

describe('LogicReviewPanel', () => {
  it('lists rooms with counts, opens a room and shows the finding in 3D at the start date', async () => {
    fetchLogicCheck.mockResolvedValue(RESULT);
    const onFocus = vi.fn();
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={onFocus} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText('Room 101'));
    const card = await screen.findByText('Pipes L1');
    fireEvent.click(card);
    expect(onFocus).toHaveBeenLastCalledWith({ elementIds: ['e-wall', 'e-pipe'], timeMs: Date.UTC(2027, 2, 10) });
    expect(screen.getByText(/Starts 11 days before/)).toBeTruthy();
  });

  it('proposes the missing link through the review gate and shows the proposal', async () => {
    fetchLogicCheck.mockResolvedValue(RESULT);
    proposeLogicLink.mockResolvedValue({ action_id: 'act-1', status: 'proposed' });
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText('Room 101'));
    fireEvent.click(await screen.findByText('Pipes L1'));
    fireEvent.click(screen.getByRole('button', { name: /Propose link/ }));
    await waitFor(() => expect(proposeLogicLink).toHaveBeenCalledWith('s1', expect.objectContaining({ successor_activity_id: 'p' }), expect.any(String)));
  });

  it('marks a room reviewed with M, remembers it, and moves to the next open room', async () => {
    fetchLogicCheck.mockResolvedValue(RESULT);
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText('Room 101'));
    const row = await screen.findByText('Pipes L1');
    fireEvent.keyDown(row, { key: 'm' });
    expect(await screen.findByText('Walls L2')).toBeTruthy();
    expect(JSON.parse(localStorage.getItem('oe.logicReview.reviewed.s1.m1')!)).toEqual(['Room 101']);
  });

  it('says so when the schedule already follows the model', async () => {
    fetchLogicCheck.mockResolvedValue({ ...RESULT, findings: [], rooms: [], total_findings: 0 });
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    expect(await screen.findByText('The schedule follows the model')).toBeTruthy();
  });

  it('explains that elements must be linked first', async () => {
    fetchLogicCheck.mockResolvedValue({ ...RESULT, linked_elements: 0, findings: [], rooms: [], total_findings: 0 });
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    expect(await screen.findByText('No model elements are linked to activities')).toBeTruthy();
  });

  it('offers a retry when the check fails', async () => {
    fetchLogicCheck.mockRejectedValueOnce(new Error('boom')).mockResolvedValue(RESULT);
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /retry|try again/i }));
    expect(await screen.findByText('Room 101')).toBeTruthy();
  });

  it('tells the user when findings were cut off or elements were skipped', async () => {
    fetchLogicCheck.mockResolvedValue({ ...RESULT, total_findings: 9000, truncated: true, skipped_elements: 4 });
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    expect(await screen.findByText(/most severe of 9000 findings/)).toBeTruthy();
    expect(screen.getByText(/4 elements with oversized bounding boxes/)).toBeTruthy();
  });

  it('does not offer a link proposal for an opposite-direction finding', async () => {
    const f = { ...RESULT.findings[0]!, kind: 'inverted_logic' as const };
    fetchLogicCheck.mockResolvedValue({ ...RESULT, findings: [f, ...RESULT.findings.slice(1)] });
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText('Room 101'));
    fireEvent.click(await screen.findByText('Pipes L1'));
    expect(screen.getByText(/already links these activities the other way round/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Propose link/ })).toBeNull();
  });

  it('room rows are real buttons and the counts carry their meaning as text', async () => {
    fetchLogicCheck.mockResolvedValue(RESULT);
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    const row = await screen.findByRole('button', { name: /Room 101/ });
    expect(row.textContent).toMatch(/Wrong order/);
    expect(row.closest('[role="listitem"]')).not.toBe(row);
  });

  it('opening a room and moving focus does not change the 3D view', async () => {
    fetchLogicCheck.mockResolvedValue(RESULT);
    const onFocus = vi.fn();
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={onFocus} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText('Room 101'));
    const group = await screen.findByRole('group', { name: /Walls L1/ });
    await new Promise((r) => requestAnimationFrame(() => r(null)));
    group.focus();
    fireEvent.focus(group);
    expect(onFocus.mock.calls.every((c) => c[0] === null)).toBe(true);
    fireEvent.keyDown(group, { key: 'Enter' });
    expect(onFocus).toHaveBeenLastCalledWith(expect.objectContaining({ elementIds: ['e-wall', 'e-pipe'] }));
  });

  it('shows a localized fallback, not the raw error, when the proposal fails', async () => {
    fetchLogicCheck.mockResolvedValue(RESULT);
    proposeLogicLink.mockRejectedValue(new Error('Request failed'));
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText('Room 101'));
    fireEvent.click(await screen.findByText('Pipes L1'));
    fireEvent.click(screen.getByRole('button', { name: /Propose link/ }));
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).not.toContain('Request failed');
    expect(alert.textContent).toMatch(/could not be proposed/);
  });

  it('offers a retry when the proposal card cannot be loaded', async () => {
    fetchLogicCheck.mockResolvedValue(RESULT);
    proposeLogicLink.mockResolvedValue({ action_id: 'act-1', status: 'proposed' });
    getChatAction.mockRejectedValue(new Error('404'));
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText('Room 101'));
    fireEvent.click(await screen.findByText('Pipes L1'));
    fireEvent.click(screen.getByRole('button', { name: /Propose link/ }));
    expect(await screen.findByText(/proposal could not be loaded/)).toBeTruthy();
  });

  it('Escape goes from a room back to the list and, from the list, closes the panel', async () => {
    fetchLogicCheck.mockResolvedValue(RESULT);
    const onClose = vi.fn();
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={onClose} />);
    fireEvent.click(await screen.findByText('Room 101'));
    const row = await screen.findByText('Pipes L1');
    fireEvent.keyDown(row, { key: 'Escape' });
    expect(await screen.findByText('L2')).toBeTruthy();
    expect(screen.queryByText('Pipes L1')).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(screen.getByText('L2'), { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('N opens the next open room without marking the current one reviewed', async () => {
    fetchLogicCheck.mockResolvedValue(RESULT);
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText('Room 101'));
    fireEvent.keyDown(await screen.findByText('Pipes L1'), { key: 'n' });
    expect(await screen.findByText('Walls L2')).toBeTruthy();
    expect(localStorage.getItem('oe.logicReview.reviewed.s1.m1')).toBeNull();
  });

  it('P proposes the link of the focused finding and arrows move between rows', async () => {
    fetchLogicCheck.mockResolvedValue(RESULT);
    proposeLogicLink.mockResolvedValue({ action_id: 'act-1', status: 'proposed' });
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText('Room 101'));
    const group = await screen.findByRole('group', { name: /Walls L1/ });
    group.focus();
    fireEvent.keyDown(group, { key: 'p' });
    await waitFor(() =>
      expect(proposeLogicLink).toHaveBeenCalledWith('s1', expect.objectContaining({ successor_activity_id: 'p' }), expect.any(String)),
    );
    fireEvent.click(screen.getByRole('button', { name: /Back|All rooms/i }));
    const rows = document.querySelectorAll<HTMLElement>('[data-row]');
    rows[0]!.focus();
    fireEvent.keyDown(rows[0]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[1]);
  });

  it('shows an empty state when the project has no schedule', async () => {
    listSchedules.mockResolvedValue({ items: [], total: 0 });
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    expect(await screen.findByText('This project has no schedule yet')).toBeTruthy();
    expect(fetchLogicCheck).not.toHaveBeenCalled();
  });

  it('shows a busy skeleton while the check is running', async () => {
    fetchLogicCheck.mockImplementation(() => new Promise(() => {}));
    const { container } = wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    await waitFor(() => expect(fetchLogicCheck).toHaveBeenCalled());
    expect(container.querySelector('[aria-busy="true"]')).not.toBeNull();
  });

  it('shows a skeleton, never a blank body, while the check has no result yet', async () => {
    fetchLogicCheck.mockImplementation(() => new Promise(() => {}));
    const { container } = wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    await waitFor(() => expect(listSchedules).toHaveBeenCalled());
    expect(container.querySelector('[aria-busy="true"]')).toBeTruthy();
  });

  it('does not show the previous schedule reviewed ticks for a new model', async () => {
    localStorage.setItem('oe.logicReview.reviewed.s1.m1', JSON.stringify(['Room 101']));
    fetchLogicCheck.mockResolvedValue(RESULT);
    const ui = (m: string) => (
      <LogicReviewPanel projectId="p1" modelId={m} onFocus={vi.fn()} onClose={vi.fn()} />
    );
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapIt = (m: string) => (
      <QueryClientProvider client={qc}>
        <MemoryRouter>{ui(m)}</MemoryRouter>
      </QueryClientProvider>
    );
    const { rerender } = render(wrapIt('m1'));
    expect((await screen.findByRole('button', { name: /Room 101/ })).querySelector('[role="img"]')).toBeTruthy();
    rerender(wrapIt('m2'));
    expect((await screen.findByRole('button', { name: /Room 101/ })).querySelector('[role="img"]')).toBeNull();
  });

  it('names activities Predecessor / Successor and shows the M, N, P shortcuts visibly', async () => {
    fetchLogicCheck.mockResolvedValue(RESULT);
    wrap(<LogicReviewPanel projectId="p1" modelId="m1" onFocus={vi.fn()} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText('Room 101'));
    fireEvent.click(await screen.findByText('Pipes L1'));
    expect(screen.getByText('Predecessor')).toBeTruthy();
    expect(screen.getByText('Successor')).toBeTruthy();
    expect(screen.getByRole('button', { name: /Propose link/ }).textContent).toMatch(/P$/);
    expect(screen.getByRole('button', { name: /Mark room reviewed/ }).textContent).toMatch(/M$/);
    expect(screen.getByRole('button', { name: /Next room/ }).textContent).toMatch(/N$/);
  });

  it('docks above the 4D scrubber on narrow screens and maps a focus to isolated ids', () => {
    expect(LOGIC_REVIEW_DOCK_CLASS).not.toMatch(/bottom-2(?![0-9])/);
    expect(LOGIC_REVIEW_DOCK_CLASS).toMatch(/bottom-16(?![0-9])/);
    expect(focusElementIds({ elementIds: ['a', 'b'], timeMs: 1 })).toEqual(['a', 'b']);
    expect(focusElementIds({ elementIds: [], timeMs: 1 })).toBeNull();
    expect(focusElementIds(null)).toBeNull();
  });
});
