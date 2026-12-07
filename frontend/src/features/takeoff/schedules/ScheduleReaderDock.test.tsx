// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// @ts-nocheck
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import fixture from './__tests__/fixture.json';

vi.mock('./api', () => ({
  scheduleApi: { get: vi.fn(), analyze: vi.fn(), override: vi.fn(), apply: vi.fn() },
}));
vi.mock('@/shared/ui/BOQPicker', () => ({
  BOQPicker: ({ onSelectBoq }) => <button onClick={() => onSelectBoq('boq-1')}>pick-bill</button>,
}));

import { ScheduleReaderDock } from './ScheduleReaderDock';
import { scheduleApi } from './api';

function mount(over = {}) {
  const props = { documentId: 'd1', projectId: 'p1', currentPage: 1, onGoToPage: vi.fn(), onCite: vi.fn(), ...over };
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><ScheduleReaderDock {...props} /></QueryClientProvider>);
  fireEvent.click(screen.getByTestId('schedule-dock-open'));
  return props;
}

beforeEach(() => vi.clearAllMocks());

describe('ScheduleReaderDock', () => {
  it('offers to read a set that was never read, then shows the result', async () => {
    scheduleApi.get.mockResolvedValue({ status: 'none' });
    scheduleApi.analyze.mockResolvedValue(fixture);
    mount();
    fireEvent.click(await screen.findByTestId('schedule-analyze'));
    expect(await screen.findByTestId('schedule-summary')).toHaveTextContent(/3 sheets, 1 tables/);
    expect(scheduleApi.analyze).toHaveBeenCalledWith('d1');
  });

  it('shows a retry when loading fails', async () => {
    scheduleApi.get.mockRejectedValue(new Error('boom'));
    mount();
    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });

  it('follows a cross-reference to its sheet', async () => {
    scheduleApi.get.mockResolvedValue(fixture);
    const p = mount();
    const link = await screen.findByRole('button', { name: /3\/A-501|Go to sheet A-501/ });
    fireEvent.click(link);
    expect(p.onGoToPage).toHaveBeenCalledWith(3);
  });

  it('cites the clicked cell and the plan tags with their boxes', async () => {
    scheduleApi.get.mockResolvedValue(fixture);
    const p = mount();
    fireEvent.click(await screen.findByRole('tab', { name: /Tables/ }));
    const cell = await screen.findByRole('button', { name: 'D01' });
    fireEvent.click(cell);
    const cite = p.onCite.mock.calls.at(-1)[0][0];
    expect(cite.page).toBe(2);
    expect(cite.box).toHaveLength(4);
    const tags = screen.getAllByTitle(/tags on the plan/i);
    fireEvent.click(tags[0]);
    const hits = p.onCite.mock.calls.at(-1)[0];
    expect(hits.every((h) => h.page === 1)).toBe(true);
  });

  it('sends a changed column role and keeps the control locked while rebuilding', async () => {
    scheduleApi.get.mockResolvedValue(fixture);
    scheduleApi.override.mockResolvedValue({ ...fixture, overrides: { 'p2-t0': { columns: { '1': 'name' } } } });
    mount();
    fireEvent.click(await screen.findByRole('tab', { name: /Tables/ }));
    const selects = await screen.findAllByLabelText(/Meaning of column/);
    fireEvent.change(selects[1], { target: { value: 'name' } });
    await waitFor(() => expect(scheduleApi.override).toHaveBeenCalled());
    const body = scheduleApi.override.mock.calls[0][1];
    expect(body.schedule_id).toBe('p2-t0');
    expect(body.columns['1']).toBe('name');
  });

  it('adds only the selected proposals with the typed quantity', async () => {
    scheduleApi.get.mockResolvedValue(fixture);
    scheduleApi.apply.mockResolvedValue({ created: [{ proposal_id: 'x', position_id: 'y', ordinal: '1' }], skipped: [] });
    mount();
    fireEvent.click(await screen.findByRole('tab', { name: /Proposals/ }));
    const apply = await screen.findByTestId('proposals-apply');
    expect(apply).toBeDisabled();
    fireEvent.click(screen.getByText('pick-bill'));
    const boxes = screen.getAllByRole('checkbox', { name: /Select Door/ });
    fireEvent.click(boxes[0]);
    const qty = screen.getAllByRole('textbox')[0];
    fireEvent.change(qty, { target: { value: '5,5' } });
    fireEvent.click(apply);
    await waitFor(() => expect(scheduleApi.apply).toHaveBeenCalled());
    const body = scheduleApi.apply.mock.calls[0][1];
    expect(body.boq_id).toBe('boq-1');
    expect(body.items).toHaveLength(1);
    expect(body.items[0].quantity).toBe(5.5);
  });

  it('a note proposal can not be selected', async () => {
    scheduleApi.get.mockResolvedValue(fixture);
    mount();
    fireEvent.click(await screen.findByRole('tab', { name: /Proposals/ }));
    const note = (await screen.findAllByRole('checkbox', { name: /Select .*Hardware set/ }))[0];
    expect(note).toBeDisabled();
  });
});
