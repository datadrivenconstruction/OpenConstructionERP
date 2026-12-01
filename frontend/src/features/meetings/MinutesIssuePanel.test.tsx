// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// <MinutesIssuePanel>: a draft previews the CDE folder it will be filed in; an
// issued revision links to the stored document and lists the revisions.

import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('./minutesCdeApi', () => ({
  fetchMinutesIssuePreview: vi.fn().mockResolvedValue({
    folder: 'Meetings/Weekly site',
    folder_template: 'Meetings/{series}',
    file_name: 'MIN-MTG-001_C01.pdf',
    container_code: 'MIN-MTG-001',
    next_revision: 1,
    existing_container: false,
    suitability_code: 'S2',
    cde_state: 'shared',
    naming_violations: [],
    recipients: 3,
    problems: [],
  }),
  fetchMinutesRevisions: vi.fn().mockResolvedValue([
    {
      id: 'r2',
      meeting_id: 'm-1',
      revision_number: 2,
      status: 'issued',
      is_current: true,
      change_summary: 'Fixed the due date',
      issued_at: '2026-11-21T08:00:00Z',
      issued_by: null,
      document_id: 'd2',
      cde_container_id: 'c1',
      cde_revision_id: 'cr2',
      storage_folder: 'Meetings/Weekly site',
      cde_revision_code: 'C.02',
    },
    {
      id: 'r1',
      meeting_id: 'm-1',
      revision_number: 1,
      status: 'superseded',
      is_current: false,
      change_summary: null,
      issued_at: '2026-11-20T08:00:00Z',
      issued_by: null,
      document_id: 'd1',
      cde_container_id: 'c1',
      cde_revision_id: 'cr1',
      storage_folder: 'Meetings/Weekly site',
      cde_revision_code: 'C.01',
    },
  ]),
  cdeContainerLink: (id: string) => `/cde?container=${id}`,
}));

import { MinutesIssuePanel } from './MinutesIssuePanel';
import type { Minutes } from './api';

function minutes(over: Partial<Minutes>): Minutes {
  return {
    id: 'min-1',
    project_id: 'p-1',
    meeting_id: 'm-1',
    status: 'draft',
    content: {} as Minutes['content'],
    next_meeting_date: null,
    issued_at: null,
    issued_by: null,
    distributed_at: null,
    distributed_to: [],
    created_at: '2026-11-20T00:00:00Z',
    updated_at: '2026-11-20T00:00:00Z',
    ...over,
  };
}

function renderPanel(m: Minutes, onRevise = vi.fn(), onOptionsChange = vi.fn()) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <MinutesIssuePanel
          meetingId="m-1"
          minutes={m}
          options={{ distribute: true }}
          onOptionsChange={onOptionsChange}
          onRevise={onRevise}
          reviseBusy={false}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('MinutesIssuePanel', () => {
  it('previews the folder a draft will be filed in and reports option changes', async () => {
    const onOptionsChange = vi.fn();
    renderPanel(minutes({}), vi.fn(), onOptionsChange);
    expect((await screen.findByTestId('minutes-issue-folder')).textContent).toBe('Meetings/Weekly site');
    fireEvent.change(screen.getByTestId('minutes-issue-folder-input'), { target: { value: 'Site/Minutes' } });
    expect(onOptionsChange).toHaveBeenCalledWith({ distribute: true, folder: 'Site/Minutes' });
  });

  it('links an issued revision to its stored document, lists revisions and offers a correction', async () => {
    const onRevise = vi.fn();
    renderPanel(
      minutes({ status: 'issued', cde_container_id: 'c1', document_id: 'd2', storage_folder: 'Meetings/Weekly site' }),
      onRevise,
    );
    const link = screen.getByTestId('minutes-document-link');
    expect(link.getAttribute('href')).toBe('/cde?container=c1');
    expect(await screen.findByText('C.02')).toBeTruthy();
    expect(screen.getByText('C.01')).toBeTruthy();
    fireEvent.click(screen.getByText('Correct as a new revision'));
    expect(onRevise).toHaveBeenCalled();
    expect(screen.queryByTestId('minutes-issue-folder')).toBeNull();
  });
});
