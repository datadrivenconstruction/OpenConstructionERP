import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('./api', () => ({
  documentTablesApi: {
    listSets: vi.fn(),
    getSet: vi.fn(),
    extract: vi.fn(),
    exportSet: vi.fn(),
    diff: vi.fn(),
    createVersion: vi.fn(),
    listMappings: vi.fn(),
    push: vi.fn(),
  },
}));

vi.mock('@/shared/ui/BOQPicker', () => ({ BOQPicker: () => null }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) => {
      const fallback = (opts?.defaultValue as string | undefined) ?? key;
      return fallback.replace(/\{\{(\w+)\}\}/g, (_, name: string) =>
        opts && opts[name] !== undefined ? String(opts[name]) : `{{${name}}}`,
      );
    },
  }),
  initReactI18next: { type: '3rdParty', init: () => {} },
}));

import { documentTablesApi } from './api';
import type { TableSet } from './api';
import { DocumentTablesPanel } from './DocumentTablesPanel';

const api = vi.mocked(documentTablesApi);

function renderPanel() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <DocumentTablesPanel documentId="doc-1" projectId="proj-1" />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('DocumentTablesPanel', () => {
  it('offers extraction when the document has no table set', async () => {
    api.listSets.mockResolvedValue([]);
    renderPanel();
    expect(await screen.findByText('Find tables')).toBeTruthy();
  });

  it('previews an extracted table and offers the export', async () => {
    const table = {
      index: 0,
      page: 1,
      title: 'Door schedule',
      columns: [
        { key: 'c0', header: 'Pos.', kind: 'text' as const },
        { key: 'c1', header: 'Qty', kind: 'number' as const },
      ],
      rows: [{ id: 'r1', cells: ['01.01', '12'] }],
      warnings: [],
    };
    const set: TableSet = {
      id: 'set-1',
      project_id: 'proj-1',
      source_kind: 'document',
      source_id: 'doc-1',
      source_name: 'doors.pdf',
      source_format: 'pdf',
      source_version: 1,
      status: 'extracted',
      tables: [table],
      selected: [],
      current_tables: [table],
      info: {},
      schedule_document_id: null,
      schedule_version: 0,
      created_at: '2026-01-01T00:00:00Z',
    };
    api.listSets.mockResolvedValue([
      {
        id: 'set-1',
        source_id: 'doc-1',
        source_name: 'doors.pdf',
        status: 'extracted',
        table_count: 1,
        schedule_document_id: null,
        schedule_version: 0,
        created_at: set.created_at,
      },
    ]);
    api.getSet.mockResolvedValue(set);
    api.listMappings.mockResolvedValue([]);
    renderPanel();
    expect((await screen.findAllByText('Door schedule')).length).toBeGreaterThan(0);
    expect(screen.getAllByText('Pos.').length).toBeGreaterThan(0);
    expect(screen.getByText('Export to Excel')).toBeTruthy();
    expect(screen.getByText('Add rows to a BOQ')).toBeTruthy();
  });
});
