import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';

vi.mock('@/shared/lib/api', () => ({ apiGet: vi.fn() }));

import { apiGet } from '@/shared/lib/api';
import { CommunityDrawer } from '../CommunityDrawer';
import { selectTab, topicUrl, useCommunityDrawer, type CommunityFeed, type CommunityItem } from '../api';

function item(over: Partial<CommunityItem>): CommunityItem {
  return {
    id: 'x',
    number: 1,
    type: 'idea',
    status: 'new',
    title: 't',
    excerpt: '',
    module: null,
    url: 'https://github.com/datadrivenconstruction/OpenConstructionERP/issues/1',
    votes: 0,
    comments: 0,
    created: null,
    updated: '2026-12-01T00:00:00Z',
    closed: null,
    release_version: null,
    release_url: null,
    key: null,
    ...over,
  };
}

const ITEMS: CommunityItem[] = [
  item({ id: 'a', title: 'GAEB X84 export', votes: 2, module: 'BOQ' }),
  item({ id: 'b', title: 'Dark PDF theme', votes: 9, key: 'OpenConstructionERP-d9' }),
  item({ id: 'c', title: 'Old idea', status: 'shipped', closed: '2026-12-10T00:00:00Z', release_version: '20.6.0' }),
  item({ id: 'd', type: 'question', title: 'How to import CSV?', comments: 3 }),
  item({ id: 'e', type: 'bug', status: 'shipped', title: 'Fixed crash', closed: '2026-12-12T00:00:00Z' }),
  item({ id: 'f', title: 'Declined idea', status: 'declined' }),
];

function feed(over: Partial<CommunityFeed> = {}): CommunityFeed {
  return {
    state: 'ok',
    generated: null,
    community_url: 'https://openconstructionerp.com/community',
    vote_in_app: false,
    items: ITEMS,
    ...over,
  };
}

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe('selectTab', () => {
  it('ranks open ideas by votes and skips shipped and declined', () => {
    expect(selectTab(ITEMS, 'ideas').map((i) => i.id)).toEqual(['b', 'a']);
  });
  it('lists questions only', () => {
    expect(selectTab(ITEMS, 'questions').map((i) => i.id)).toEqual(['d']);
  });
  it('lists shipped items newest first, any type', () => {
    expect(selectTab(ITEMS, 'shipped').map((i) => i.id)).toEqual(['e', 'c']);
  });
  it('searches title and module', () => {
    expect(selectTab(ITEMS, 'ideas', 'boq').map((i) => i.id)).toEqual(['a']);
  });
  it('falls back to the community page without a url', () => {
    expect(topicUrl(item({ url: null }))).toContain('/community?product=erp');
  });
});

describe('CommunityDrawer', () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
    useCommunityDrawer.setState({ open: true, tab: 'ideas' });
  });

  it('shows ideas with votes and a vote link, then switches tabs by keyboard', async () => {
    vi.mocked(apiGet).mockResolvedValue(feed());
    wrap(<CommunityDrawer />);
    const rows = await screen.findAllByTestId('community-row');
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent('Dark PDF theme');
    const votes = screen.getAllByTestId('community-vote-link');
    expect(votes[0]).toHaveAttribute('href', 'https://openconstructionerp.com/community?t=OpenConstructionERP-d9');
    expect(votes[1]).toHaveAttribute('href', 'https://github.com/datadrivenconstruction/OpenConstructionERP/issues/1');
    fireEvent.keyDown(screen.getByTestId('community-tab-ideas'), { key: 'ArrowRight' });
    await waitFor(() => expect(screen.getByTestId('community-tab-questions')).toHaveAttribute('aria-selected', 'true'));
    expect(screen.getByText('How to import CSV?')).toBeInTheDocument();
    expect(screen.queryByTestId('community-vote-link')).toBeNull();
  });

  it('filters by search and shows the no-match state', async () => {
    vi.mocked(apiGet).mockResolvedValue(feed());
    wrap(<CommunityDrawer />);
    await screen.findAllByTestId('community-row');
    fireEvent.change(screen.getByTestId('community-search'), { target: { value: 'zzz' } });
    expect(screen.getByTestId('community-empty')).toBeInTheDocument();
  });

  it('degrades to an offline state when the server has no internet', async () => {
    vi.mocked(apiGet).mockResolvedValue(feed({ state: 'offline', items: [] }));
    wrap(<CommunityDrawer />);
    expect(await screen.findByTestId('community-offline')).toBeInTheDocument();
  });

  it('treats a failed request as offline', async () => {
    vi.mocked(apiGet).mockRejectedValue(new Error('boom'));
    wrap(<CommunityDrawer />);
    expect(await screen.findByTestId('community-offline')).toBeInTheDocument();
  });

  it('hides the per-row vote link once voting works in the app', async () => {
    vi.mocked(apiGet).mockResolvedValue(feed({ vote_in_app: true }));
    wrap(<CommunityDrawer />);
    await screen.findAllByTestId('community-row');
    expect(screen.queryByTestId('community-vote-link')).toBeNull();
  });
});
