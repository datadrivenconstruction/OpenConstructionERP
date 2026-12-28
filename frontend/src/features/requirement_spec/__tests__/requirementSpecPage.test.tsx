// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The requirement specification workspace as an engineer meets it: the first
// action on an empty project, the review of an extracted source that only a
// person can confirm, a suggested link with its confidence waiting for
// confirmation, and the file reader that feeds the ingest call.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

vi.mock('react-i18next', async () => (await import('@/features/engineering_brief/__tests__/i18nMock')).i18nMockModule);
vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>();
  return {
    ...actual,
    listProfiles: vi.fn(),
    listSources: vi.fn(),
    listArticles: vi.fn(),
    getArticle: vi.fn(),
    reviewSource: vi.fn(),
    confirmTarget: vi.fn(),
    ingestSource: vi.fn(),
    searchBoqItems: vi.fn(),
    linkBoqItem: vi.fn(),
    downloadReleaseSheet: vi.fn(),
  };
});
vi.mock('@/features/requirements/api', () => ({ fetchRequirementSetDetail: vi.fn() }));

import { fetchRequirementSetDetail } from '@/features/requirements/api';
import * as api from '../api';
import type { Article, Profile, Source } from '../api';
import { RequirementSpecPage } from '../RequirementSpecPage';
import { contentHash, parseDelimited, parseJsonRows } from '../sourceFile';

const mocked = vi.mocked(api);

const profile: Profile = {
  id: 'pr1',
  code: 'SPEC',
  name: 'Specification tables',
  source_kind: 'document',
  element_scheme: 'ifc',
  mapping: { columns: {} },
  is_active: true,
};

const source = (over: Partial<Source> = {}): Source => ({
  id: 's1',
  profile_id: 'pr1',
  source_ref: 'walls-spec.csv',
  source_hash: 'a'.repeat(64),
  status: 'extracted',
  requirement_set_id: 'set1',
  requirement_count: 2,
  extracted_at: '2026-12-01T10:00:00Z',
  reviewed_at: null,
  note: '',
  ...over,
});

const article = (over: Partial<Article> = {}): Article => ({
  id: 'a1',
  code: 'W-01',
  title: 'External wall',
  article_kind: 'assembly',
  status: 'draft',
  released_version: 0,
  description: '',
  attributes: {},
  spec_hash: 'h',
  release_state: 'none',
  targets: [
    {
      id: 't1',
      requirement_id: 'r1',
      selector_kind: 'ifc_class',
      selector_ref: 'IfcWall',
      link_source: 'ai',
      confidence: 0.72,
      confirmed: false,
      requirement: {
        id: 'r1',
        entity: 'Wall',
        attribute: 'fire_rating',
        constraint_type: 'min',
        constraint_value: '90',
        unit: 'min',
        category: 'fire',
        priority: 'must',
        verification_method: 'inspection',
        source_ref: 'walls-spec.csv',
      },
    },
  ],
  lines: [],
  findings: [{ code: 'target_unconfirmed', severity: 'warning', ref: 'W-01:r1' }],
  source_findings: [],
  releases: [],
  verification: { release_id: null, pass: 0, fail: 0, waived: 0, pending: 0, unverified: 0, total: 0 },
  ...over,
});

function renderPage(path = '/projects/p1/requirement-spec') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/projects/:projectId/requirement-spec" element={<RequirementSpecPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  mocked.listProfiles.mockResolvedValue({ items: [profile] });
  mocked.listSources.mockResolvedValue({ items: [source()], findings: [] });
  mocked.listArticles.mockResolvedValue({ items: [], total: 0 });
  vi.mocked(fetchRequirementSetDetail).mockResolvedValue({
    id: 'set1',
    requirements: [
      {
        id: 'r1',
        entity: 'Wall',
        attribute: 'fire_rating',
        constraint_type: 'min',
        constraint_value: '90',
        unit: 'min',
        confidence: 0.64,
        source_ref: 'walls-spec.csv, row 2',
        metadata: { reqspec_source: 's1' },
      },
      { id: 'r9', entity: 'Slab', attribute: 'thickness', constraint_type: 'min', constraint_value: '200', unit: 'mm', confidence: null, source_ref: '', metadata: {} },
    ],
  } as never);
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('RequirementSpecPage', () => {
  it('offers a source profile as the first action on an empty project', async () => {
    mocked.listProfiles.mockResolvedValue({ items: [] });
    mocked.listSources.mockResolvedValue({ items: [], findings: [] });
    renderPage();
    expect(await screen.findByText('Start with a source profile')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'New profile' })).toBeTruthy();
  });

  it('lists sources with their state and counts what needs attention', async () => {
    renderPage();
    const table = await screen.findByTestId('reqspec-sources');
    expect(within(table).getByText('walls-spec.csv')).toBeTruthy();
    expect(within(table).getByText('Awaiting review')).toBeTruthy();
    expect(within(table).getByText('SPEC')).toBeTruthy();
  });

  it('shows what a source extracted, with its confidence, and records the review only on confirm', async () => {
    mocked.reviewSource.mockResolvedValue(source({ status: 'reviewed', reviewed_at: '2026-12-02T09:00:00Z' }));
    renderPage();
    fireEvent.click(await screen.findByTestId('reqspec-review-s1'));
    const rows = await screen.findByTestId('reqspec-review-rows');
    // Only the requirement this source created is under review, not the rest of the set.
    expect(within(rows).getByText('fire_rating')).toBeTruthy();
    expect(within(rows).queryByText('thickness')).toBeNull();
    expect(within(rows).getByText(/64/)).toBeTruthy();
    expect(mocked.reviewSource).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('reqspec-review-confirm'));
    await waitFor(() => expect(mocked.reviewSource).toHaveBeenCalledWith('p1', 's1'));
  });

  it('asks for an article when the project has none', async () => {
    renderPage('/projects/p1/requirement-spec?tab=articles');
    expect(await screen.findByText('No article yet')).toBeTruthy();
  });

  it('keeps an AI-suggested link out of the specification until a person confirms it', async () => {
    mocked.listArticles.mockResolvedValue({
      items: [{ id: 'a1', code: 'W-01', title: 'External wall', article_kind: 'assembly', status: 'draft', released_version: 0 }],
      total: 1,
    });
    mocked.getArticle.mockResolvedValue(article());
    mocked.confirmTarget.mockResolvedValue({ ...article().targets[0]!, confirmed: true });
    renderPage('/projects/p1/requirement-spec?tab=articles');
    fireEvent.click(await screen.findByTestId('reqspec-article-W-01'));
    const targets = await screen.findByTestId('reqspec-targets');
    expect(within(targets).getByText(/72/)).toBeTruthy();
    expect(within(targets).getByText('AI suggestion')).toBeTruthy();
    // The finding names the requirement, not its id.
    expect(within(screen.getByTestId('reqspec-findings')).getByText(/fire_rating/)).toBeTruthy();
    fireEvent.click(screen.getByTestId('reqspec-confirm-t1'));
    await waitFor(() => expect(mocked.confirmTarget).toHaveBeenCalledWith('p1', 't1'));
  });

  it('prints a release, calls its date the release date, and links a BOQ item by code', async () => {
    const released = article({
      targets: [{ ...article().targets[0]!, confirmed: true }],
      findings: [],
      releases: [
        { id: 'rel2', article_id: 'a1', version_no: 2, status: 'current', snapshot_hash: 'h', line_count: 1, brief_issue_id: null, released_at: '2026-12-01T10:00:00Z', note: '' },
      ],
    });
    mocked.listArticles.mockResolvedValue({
      items: [{ id: 'a1', code: 'W-01', title: 'External wall', article_kind: 'assembly', status: 'released', released_version: 2 }],
      total: 1,
    });
    mocked.getArticle.mockResolvedValue(released);
    mocked.downloadReleaseSheet.mockResolvedValue();
    mocked.linkBoqItem.mockResolvedValue(released);
    mocked.searchBoqItems.mockResolvedValue({
      items: [{ position_id: 'pos1', ordinal: '03.01', description: 'Fire wall EI90', unit: 'm2', boq_name: 'Main' }],
      truncated: false,
    });
    renderPage('/projects/p1/requirement-spec?tab=articles');
    fireEvent.click(await screen.findByTestId('reqspec-article-W-01'));
    const releases = await screen.findByTestId('reqspec-releases');
    expect(within(releases).getByText('Released on')).toBeTruthy();
    expect(within(releases).queryByText('Effective from')).toBeNull();
    fireEvent.click(screen.getByTestId('reqspec-sheet-2'));
    await waitFor(() => expect(mocked.downloadReleaseSheet).toHaveBeenCalledWith('p1', released.releases[0], 'W-01', 'en'));
    const boq = screen.getByTestId('reqspec-boq-r1');
    fireEvent.click(within(boq).getByText('Link a BOQ item'));
    fireEvent.click(await within(boq).findByText('Fire wall EI90'));
    await waitFor(() => expect(mocked.linkBoqItem).toHaveBeenCalledWith('p1', 'a1', { requirement_id: 'r1', position_id: 'pos1' }));
  });
});

describe('source file reader', () => {
  it('reads a semicolon table with quoted cells', () => {
    const parsed = parseDelimited('\uFEFFentity;attribute;constraint_type;constraint_value\nWall;fire_rating;min;"90"\n"Door; fire";width;equals;"1,0"\n');
    expect(parsed.columns).toEqual(['entity', 'attribute', 'constraint_type', 'constraint_value']);
    expect(parsed.rows).toHaveLength(2);
    expect(parsed.rows[1]).toEqual({ entity: 'Door; fire', attribute: 'width', constraint_type: 'equals', constraint_value: '1,0' });
  });

  it('reads a JSON array of objects as strings', () => {
    const parsed = parseJsonRows('[{"entity":"Wall","constraint_value":90},{"entity":"Slab","unit":null}]');
    expect(parsed.columns).toEqual(['entity', 'constraint_value', 'unit']);
    expect(parsed.rows[0]).toEqual({ entity: 'Wall', constraint_value: '90' });
    expect(parsed.rows[1]).toEqual({ entity: 'Slab', unit: '' });
  });

  it('hashes content to the 64 hex characters the API keeps', async () => {
    const hash = await contentHash('entity\nWall\n');
    expect(hash).toMatch(/^[0-9a-f]{64}$/);
    expect(await contentHash('entity\nWall\n')).toBe(hash);
  });
});
