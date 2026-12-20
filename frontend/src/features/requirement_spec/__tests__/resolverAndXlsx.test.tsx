// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Element matching and the Excel import as a coordinator uses them: an
// ambiguous requirement whose suggestions show their confidence and count only
// once confirmed, elements picked by hand, a requirement set aside with its
// reason, and a workbook mapped, previewed with its bad rows and imported.

import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';

vi.mock('react-i18next', async () => (await import('@/features/engineering_brief/__tests__/i18nMock')).i18nMockModule);
vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>();
  return {
    ...actual,
    getResolution: vi.fn(),
    resolveRequirement: vi.fn(),
    linkTarget: vi.fn(),
    parseXlsx: vi.fn(),
    ingestSource: vi.fn(),
  };
});

import * as api from '../api';
import type { ArticleSummary, IngestResult, Profile, ResolutionQueue, XlsxSheet } from '../api';
import { ResolverTab } from '../ResolverTab';
import { XlsxImportDialog, suggestMapping } from '../XlsxImportDialog';

const mocked = vi.mocked(api);

function wrap(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

const req = (id: string, entity: string, attribute: string) => ({
  id,
  entity,
  attribute,
  constraint_type: 'min',
  constraint_value: '90',
  unit: 'min',
  category: 'fire',
  priority: 'must',
  verification_method: 'test',
  source_ref: 'walls-spec.xlsx, row 3',
});

const queue: ResolutionQueue = {
  items: [
    {
      requirement: req('r1', 'Wall', 'fire_rating'),
      state: 'ambiguous',
      note: '',
      candidates: [
        { target_id: 't1', article_id: 'a1', article_code: 'W-01', article_title: 'External wall', selector_kind: 'ifc_class', selector_ref: 'IfcWall', link_source: 'ai', confidence: 0.82 },
        { target_id: 't2', article_id: 'a1', article_code: 'W-01', article_title: 'External wall', selector_kind: 'ifc_class', selector_ref: 'IfcCurtainWall', link_source: 'ai', confidence: 0.41 },
      ],
    },
    { requirement: req('r2', 'Door', 'width'), state: 'missing', note: '', candidates: [] },
    { requirement: req('r3', 'Slab', 'thickness'), state: 'not_applicable', note: 'Ground slab by others', candidates: [] },
  ],
  counts: { ambiguous: 1, suggested: 0, missing: 1, not_applicable: 1, resolved: 4 },
};

const articles: ArticleSummary[] = [{ id: 'a1', code: 'W-01', title: 'External wall', article_kind: 'assembly', status: 'draft', released_version: 0 }];

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('ResolverTab', () => {
  it('shows open requirements with the confidence of each suggestion and confirms only what the person ticks', async () => {
    mocked.getResolution.mockResolvedValue(queue);
    mocked.resolveRequirement.mockResolvedValue({ requirement_id: 'r1', state: 'resolved' });
    wrap(<ResolverTab projectId="p1" articles={articles} />);

    const row = await screen.findByTestId('reqspec-resolution-r1');
    expect(within(row).getByText('Several suggestions')).toBeTruthy();
    expect(within(row).getByText(/82/)).toBeTruthy();
    expect(within(row).getByText(/41/)).toBeTruthy();
    // The set-aside one stays out of the open list.
    expect(screen.queryByTestId('reqspec-resolution-r3')).toBeNull();
    expect(screen.getByTestId('reqspec-resolver-filter-open').textContent).toContain('2');

    const confirm = within(row).getByTestId('reqspec-confirm-r1') as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    fireEvent.click(within(row).getAllByRole('checkbox')[0]!);
    fireEvent.click(confirm);
    await waitFor(() => expect(mocked.resolveRequirement).toHaveBeenCalledWith('p1', 'r1', { action: 'confirm', target_ids: ['t1'] }));
  });

  it('applies a requirement to elements picked by hand and settles it with the new links', async () => {
    mocked.getResolution.mockResolvedValue(queue);
    mocked.linkTarget.mockResolvedValueOnce({ id: 'n1' } as never).mockResolvedValueOnce({ id: 'n2' } as never);
    mocked.resolveRequirement.mockResolvedValue({ requirement_id: 'r2', state: 'resolved' });
    wrap(<ResolverTab projectId="p1" articles={articles} />);

    fireEvent.click(await screen.findByTestId('reqspec-pick-r2'));
    const form = screen.getByTestId('reqspec-pick-form-r2');
    fireEvent.change(within(form).getByLabelText('Elements addressed by'), { target: { value: 'ifc_class' } });
    fireEvent.change(screen.getByTestId('reqspec-pick-refs-r2'), { target: { value: 'IfcDoor\nIfcWindow' } });
    fireEvent.click(screen.getByTestId('reqspec-pick-save-r2'));

    await waitFor(() => expect(mocked.resolveRequirement).toHaveBeenCalledWith('p1', 'r2', { action: 'confirm', target_ids: ['n1', 'n2'] }));
    expect(mocked.linkTarget).toHaveBeenNthCalledWith(1, 'p1', 'a1', { requirement_id: 'r2', selector_kind: 'ifc_class', selector_ref: 'IfcDoor' });
    expect(mocked.linkTarget).toHaveBeenNthCalledWith(2, 'p1', 'a1', { requirement_id: 'r2', selector_kind: 'ifc_class', selector_ref: 'IfcWindow' });
  });

  it('sets a requirement aside with its reason and reopens one set aside before', async () => {
    mocked.getResolution.mockResolvedValue(queue);
    mocked.resolveRequirement.mockResolvedValue({ requirement_id: 'r2', state: 'not_applicable' });
    wrap(<ResolverTab projectId="p1" articles={articles} />);

    fireEvent.click(await screen.findByTestId('reqspec-na-r2'));
    fireEvent.change(screen.getByTestId('reqspec-na-note-r2'), { target: { value: 'Fire doors are in another package' } });
    fireEvent.click(screen.getByTestId('reqspec-na-save-r2'));
    await waitFor(() =>
      expect(mocked.resolveRequirement).toHaveBeenCalledWith('p1', 'r2', { action: 'not_applicable', note: 'Fire doors are in another package' }),
    );

    fireEvent.click(screen.getByTestId('reqspec-resolver-filter-not_applicable'));
    const setAside = await screen.findByTestId('reqspec-resolution-r3');
    expect(within(setAside).getByText('Ground slab by others')).toBeTruthy();
    fireEvent.click(within(setAside).getByTestId('reqspec-reopen-r3'));
    await waitFor(() => expect(mocked.resolveRequirement).toHaveBeenCalledWith('p1', 'r3', { action: 'reopen', note: '' }));
  });

  it('says so when every requirement is matched', async () => {
    mocked.getResolution.mockResolvedValue({ items: [], counts: { ambiguous: 0, suggested: 0, missing: 0, not_applicable: 0, resolved: 3 } });
    wrap(<ResolverTab projectId="p1" articles={articles} />);
    expect(await screen.findByText('Every requirement is matched to its elements')).toBeTruthy();
  });
});

/* ── Excel import ─────────────────────────────────────────────────────── */

const profile: Profile = {
  id: 'pr1',
  code: 'SPEC',
  name: 'Specification tables',
  source_kind: 'document',
  element_scheme: 'ifc',
  mapping: { columns: { entity: 'Bauteil' } },
  is_active: true,
};

const sheet: XlsxSheet = {
  sheet: 'Requirements',
  sheets: ['Requirements'],
  header_row: 4,
  columns: ['Bauteil', 'Attribute', 'Operator', 'Value', 'Unit'],
  rows: [
    { Bauteil: 'Wall', Attribute: 'fire_rating', Operator: 'min', Value: '90', Unit: 'min' },
    { Bauteil: '', Attribute: 'u_value', Operator: 'max', Value: '0.24', Unit: '' },
    { Bauteil: 'Door', Attribute: 'width', Operator: 'min', Value: '0.9', Unit: 'm' },
  ],
  row_numbers: [5, 6, 8],
  truncated: false,
  source_hash: 'b'.repeat(64),
};

const preview: IngestResult = {
  state: null,
  created: 2,
  duplicates: 0,
  skipped: 1,
  rejected: [{ row: 2, problems: ['entity_missing'] }],
  orphaned: [],
  unchanged: false,
  dry_run: true,
};

describe('XlsxImportDialog', () => {
  it('suggests the profile column first, then a header named like the field', () => {
    const label = (f: string) => (f === 'constraint_value' ? 'Value' : f);
    expect(suggestMapping(sheet.columns, profile, label)).toEqual({
      entity: 'Bauteil',
      attribute: 'Attribute',
      constraint_value: 'Value',
      unit: 'Unit',
    });
  });

  it('maps the header, previews bad rows by their sheet row and imports only on request', async () => {
    mocked.parseXlsx.mockResolvedValue(sheet);
    mocked.ingestSource.mockImplementation(async (_p, body) => (body.dry_run ? preview : { ...preview, dry_run: false, state: null }));
    const onDone = vi.fn();
    wrap(<XlsxImportDialog projectId="p1" profiles={[profile]} open onClose={() => {}} onDone={onDone} />);

    const file = new File(['x'], 'walls.xlsx');
    fireEvent.change(screen.getByTestId('reqspec-xlsx-file'), { target: { files: [file] } });
    await waitFor(() => expect(mocked.parseXlsx).toHaveBeenCalledWith('p1', file, 'SPEC', undefined));
    expect((await screen.findByTestId('reqspec-xlsx-map-entity') as HTMLSelectElement).value).toBe('Bauteil');
    fireEvent.change(screen.getByTestId('reqspec-xlsx-map-constraint_type'), { target: { value: 'Operator' } });

    const rejected = await screen.findByTestId('reqspec-xlsx-rejected');
    expect(within(rejected).getByText('6')).toBeTruthy();
    expect(within(rejected).getByText('element missing')).toBeTruthy();
    expect(mocked.ingestSource).toHaveBeenLastCalledWith('p1', expect.objectContaining({ dry_run: true, source_ref: 'walls.xlsx', columns: expect.objectContaining({ constraint_type: 'Operator', entity: 'Bauteil' }) }));
    expect(onDone).not.toHaveBeenCalled();

    const commit = screen.getByTestId('reqspec-xlsx-commit') as HTMLButtonElement;
    await waitFor(() => expect(commit.disabled).toBe(false));
    expect(commit.textContent).toContain('Import 2 requirements');
    fireEvent.click(commit);
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    const last = mocked.ingestSource.mock.calls.at(-1)![1];
    expect(last.dry_run).toBeUndefined();
    expect(last.rows).toHaveLength(3);
  });
});
