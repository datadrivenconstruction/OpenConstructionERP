// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import type { ReactNode } from 'react';
import { ClauseCitePicker } from './ClauseCitePicker';
import { NormReferencesPanel } from './NormReferencesPanel';
import { NormsRegistryPage } from './NormsRegistryPage';
import { highlightParts, normsApi, type SearchHit } from './api';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, second?: string | { defaultValue?: string }) =>
      typeof second === 'string' ? second : (second?.defaultValue ?? key),
  }),
  initReactI18next: { type: '3rdParty', init: () => {} },
}));
vi.mock('@/shared/ui/PageHeader', () => ({ PageHeader: () => <div /> }));

function wrap(node: ReactNode, path = '/norms-registry') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>{node}</MemoryRouter>
    </QueryClientProvider>,
  );
}

const hit: SearchHit = {
  clause_id: 'c1',
  document_id: 'd1',
  number: '5.2',
  title: 'Mindestbewehrung',
  highlight: 'Die \u0002Bewehrung\u0003 der Wände',
  rank: 3,
  citation: 'DIN 1045:2008, Abschnitt 5.2',
  deep_link: '/norms-registry?document=d1&clause=c1',
  document_code: 'DIN 1045',
  document_title: 'Tragwerke',
  document_status: 'superseded',
  country: 'DE',
  discipline: '',
  match: 'text',
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('highlightParts', () => {
  it('splits marked runs without parsing HTML', () => {
    expect(highlightParts('a \u0002b\u0003 <i>c</i>')).toEqual([
      { text: 'a ', mark: false },
      { text: 'b', mark: true },
      { text: ' <i>c</i>', mark: false },
    ]);
    expect(highlightParts('\u0002open')).toEqual([{ text: 'open', mark: true }]);
    expect(highlightParts('')).toEqual([]);
  });
});

describe('ClauseCitePicker', () => {
  it('searches and hands the picked clause back', async () => {
    const search = vi
      .spyOn(normsApi, 'search')
      .mockResolvedValue({ query: 'Bewehrung', items: [hit], total: 1, trigram: false });
    const onSelect = vi.fn();
    wrap(<ClauseCitePicker onSelect={onSelect} projectId="p1" />);
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'Bewehrung' } });
    const item = await screen.findByText('DIN 1045:2008, Abschnitt 5.2');
    expect(search).toHaveBeenCalledWith(expect.objectContaining({ q: 'Bewehrung', project_id: 'p1' }));
    expect(screen.getByText('Bewehrung').tagName).toBe('MARK');
    expect(screen.getByText('superseded')).toBeTruthy();
    fireEvent.click(item);
    expect(onSelect).toHaveBeenCalledWith(hit);
  });
});

describe('NormsRegistryPage', () => {
  it('guides an empty registry to presets and import', async () => {
    vi.spyOn(normsApi, 'stats').mockResolvedValue({
      documents: 0,
      clauses: 0,
      countries: 0,
      superseded: 0,
      links: 0,
      pending_drafts: 0,
    });
    vi.spyOn(normsApi, 'presets').mockResolvedValue([
      {
        key: 'eurocodes',
        label: 'Eurocodes',
        countries: ['EU'],
        document_count: 10,
        clause_count: 9,
        licence_note: '',
        installed: false,
      },
    ]);
    vi.spyOn(normsApi, 'drafts').mockResolvedValue([]);
    const install = vi.spyOn(normsApi, 'installPreset').mockResolvedValue({
      documents_created: 10,
      documents_skipped: 0,
      clauses_created: 9,
      document_ids: [],
    });
    wrap(<NormsRegistryPage />);
    fireEvent.click(await screen.findByText('Install or import norms'));
    fireEvent.click(await screen.findByText('Install'));
    await waitFor(() => expect(install).toHaveBeenCalled());
    expect(install.mock.calls[0]?.[0]).toBe('eurocodes');
  });
});

describe('NormReferencesPanel', () => {
  it.each([
    ['ncr', 'n1'],
    ['inspection', 'i1'],
    ['punch_item', 'p9'],
  ])('lists and cites clauses for a %s record', async (kind, id) => {
    const links = vi.spyOn(normsApi, 'links').mockResolvedValue([]);
    vi.spyOn(normsApi, 'search').mockResolvedValue({ query: 'Bewehrung', items: [hit], total: 1, trigram: false });
    const create = vi.spyOn(normsApi, 'createLink').mockResolvedValue({} as never);
    wrap(<NormReferencesPanel targetKind={kind} targetId={id} projectId="p1" />);
    expect(await screen.findByText('No clause cited yet.')).toBeTruthy();
    expect(links).toHaveBeenCalledWith({ target_kind: kind, target_id: id });
    fireEvent.click(screen.getByText('Cite a clause'));
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'Bewehrung' } });
    fireEvent.click(await screen.findByText('DIN 1045:2008, Abschnitt 5.2'));
    await waitFor(() =>
      expect(create).toHaveBeenCalledWith({ clause_id: 'c1', target_kind: kind, target_id: id, project_id: 'p1' }),
    );
  });
});
