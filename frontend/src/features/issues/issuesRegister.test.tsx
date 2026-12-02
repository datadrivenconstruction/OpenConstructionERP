// @ts-nocheck
// Issues register client: query building, row mapping, the guest page and the
// folder / issue-set branches of the public share landing page.

import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';

vi.mock('react-router-dom', async () => vi.importActual('react-router-dom'));

import { filtersToQuery } from './api';
import { ALL_ISSUE_SOURCES, fromRegisterRow } from './issueSources';
import { GuestIssuesPage } from './GuestIssuesPage';
import { SharePage } from '../file-manager/SharePage';

type Handler = (url: string, init?: RequestInit) => { status: number; body: unknown };

function stubFetch(handler: Handler) {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      const r = handler(url, init);
      return new Response(JSON.stringify(r.body), {
        status: r.status,
        headers: { 'Content-Type': 'application/json' },
      });
    }),
  );
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
});

describe('filtersToQuery', () => {
  it('sends arrays, true flags and trimmed text, and drops the rest', () => {
    const q = new URLSearchParams(
      filtersToQuery(
        'p1',
        {
          sources: ['rfi', 'punch'],
          statuses: ['open'],
          assigned_to_me: true,
          overdue: false,
          due_this_week: true,
          location: '  Level 2 ',
          company: '   ',
        },
        { sort: 'due', offset: 100, limit: 50 },
      ),
    );
    expect(q.get('project_id')).toBe('p1');
    expect(q.getAll('source')).toEqual(['rfi', 'punch']);
    expect(q.getAll('status')).toEqual(['open']);
    expect(q.get('assigned_to_me')).toBe('true');
    expect(q.get('due_this_week')).toBe('true');
    expect(q.has('overdue')).toBe(false);
    expect(q.get('location')).toBe('Level 2');
    expect(q.has('company')).toBe(false);
    expect(q.get('sort')).toBe('due');
    expect(q.get('offset')).toBe('100');
    expect(q.get('limit')).toBe('50');
  });
});

describe('fromRegisterRow', () => {
  it('maps a server row onto the hub shape, keeping staleness and overdue', () => {
    const row = fromRegisterRow({
      id: 'rfi:1',
      raw_id: '1',
      source: 'rfi',
      title: 'Clarify beam',
      status: 'open',
      raw_status: 'open',
      priority: 'high',
      assignee: 'u1',
      assignee_name: 'Ann',
      company: 'Steel Co',
      due_date: '2026-01-01',
      created_at: null,
      deep_link: '/rfi?id=1',
      reference: 'RFI-001',
      staleness: { raised_label: 'C', current_label: 'E', current_document_id: 'd2', is_stale: true },
      guest_responses: 2,
      is_overdue: true,
    });
    expect(row).toMatchObject({
      id: 'rfi:1',
      rawId: '1',
      dueDate: '2026-01-01',
      deepLink: '/rfi?id=1',
      assigneeName: 'Ann',
      company: 'Steel Co',
      guestResponses: 2,
      isOverdue: true,
    });
    expect(row.staleness?.is_stale).toBe(true);
  });

  it('lists every server-side source once', () => {
    expect(new Set(ALL_ISSUE_SOURCES).size).toBe(ALL_ISSUE_SOURCES.length);
    for (const s of ['rfi', 'inspection', 'supervision', 'task', 'defect', 'commissioning', 'opening', 'site_notice']) {
      expect(ALL_ISSUE_SOURCES).toContain(s);
    }
  });
});

const ISSUE = {
  id: 'punch:1',
  source: 'punch',
  title: 'Crack in slab',
  reference: null,
  status: 'open',
  priority: 'high',
  due_date: null,
  is_overdue: false,
  location: 'Level 2',
  staleness: null,
  responses: [],
};

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/share/issues/:token" element={<GuestIssuesPage />} />
        <Route path="/share/:token" element={<SharePage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('GuestIssuesPage', () => {
  it('lists the shared issues and posts a reply under the guest identity', async () => {
    let replied = false;
    const calls = stubFetch((url, init) => {
      if (url.endsWith('/v1/issues/public/tok/'))
        return {
          status: 200,
          body: { scope: 'issue_set', permission: 'respond', requires_password: false, expired: false },
        };
      if (url.endsWith('/issues/punch%3A1/responses/')) {
        replied = true;
        return {
          status: 201,
          body: { id: 'r1', kind: 'response', guest_name: 'Bob', body: 'Fixed', created_at: '2026-01-02T00:00:00Z' },
        };
      }
      if (url.endsWith('/v1/issues/public/tok/issues/'))
        return { status: 200, body: { permission: 'respond', items: [ISSUE], total: 1 } };
      return { status: 404, body: {} };
    });
    renderAt('/share/issues/tok');
    expect(await screen.findByText('Crack in slab')).toBeInTheDocument();

    fireEvent.click(screen.getByText(/reply/i));
    fireEvent.change(screen.getByLabelText(/your name/i), { target: { value: 'Bob' } });
    fireEvent.change(screen.getByLabelText(/your email/i), { target: { value: 'bob@sub.example' } });
    fireEvent.change(screen.getAllByLabelText(/reply/i).at(-1)!, { target: { value: 'Fixed' } });
    fireEvent.click(screen.getByText(/send reply/i));

    await waitFor(() => expect(replied).toBe(true));
    const post = calls.find((c) => c.url.endsWith('/responses/'))!;
    expect(JSON.parse(post.init!.body as string)).toMatchObject({
      guest_name: 'Bob',
      guest_email: 'bob@sub.example',
      body: 'Fixed',
    });
  });

  it('hides the reply action on a view-only link', async () => {
    stubFetch((url) => {
      if (url.endsWith('/v1/issues/public/tok/'))
        return { status: 200, body: { scope: 'issue_set', permission: 'view', requires_password: false, expired: false } };
      return { status: 200, body: { permission: 'view', items: [ISSUE], total: 1 } };
    });
    renderAt('/share/issues/tok');
    expect(await screen.findByText('Crack in slab')).toBeInTheDocument();
    expect(screen.queryByText(/^reply$/i)).toBeNull();
  });

  it('shows not-found for a revoked link', async () => {
    stubFetch(() => ({ status: 404, body: { detail: 'gone' } }));
    renderAt('/share/issues/tok');
    expect(await screen.findByTestId('guest-not-found')).toBeInTheDocument();
  });
});

describe('SharePage scopes', () => {
  it('lists the files of a folder link', async () => {
    stubFetch((url) => {
      if (url.endsWith('/share-links/ftok/'))
        return {
          status: 200,
          body: { filename: 'Drawings', requires_password: false, expired: false, scope: 'folder', permission: 'view' },
        };
      if (url.endsWith('/share-links/ftok/folder/'))
        return {
          status: 200,
          body: {
            folder_name: 'Drawings',
            files: [{ id: 'd1', name: 'A-101.pdf', file_size: 1, mime_type: null, download_url: '/api/x/d1/file/' }],
          },
        };
      return { status: 404, body: {} };
    });
    renderAt('/share/ftok');
    expect(await screen.findByText('A-101.pdf')).toBeInTheDocument();
    expect(screen.getByTestId('share-folder-files')).toBeInTheDocument();
  });

  it('sends an issue-set link to the guest issue page', async () => {
    stubFetch((url) => {
      if (url.endsWith('/v1/documents/share-links/itok/'))
        return {
          status: 200,
          body: { filename: '', requires_password: false, expired: false, scope: 'issue_set', permission: 'view' },
        };
      if (url.endsWith('/v1/issues/public/itok/'))
        return { status: 200, body: { scope: 'issue_set', permission: 'view', requires_password: false, expired: false } };
      return { status: 200, body: { permission: 'view', items: [ISSUE], total: 1 } };
    });
    renderAt('/share/itok');
    expect(await screen.findByText('Crack in slab')).toBeInTheDocument();
  });
});
