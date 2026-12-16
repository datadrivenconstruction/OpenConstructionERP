/**
 * Community drawer data: the backend's cached copy of the public community
 * feed (`GET /v1/community/feed/`). The browser never calls the community site.
 */
import { apiGet } from '@/shared/lib/api';
import { COMMUNITY_URL } from '@/shared/lib/community';

export type CommunityItemType = 'idea' | 'question' | 'bug' | 'other';
export type CommunityItemStatus = 'new' | 'planned' | 'in_progress' | 'answered' | 'shipped' | 'declined';
export type CommunityFeedState = 'ok' | 'stale' | 'offline' | 'disabled';
export type { CommunityTab } from '@/shared/lib/communityDrawer';
import type { CommunityTab } from '@/shared/lib/communityDrawer';

export interface CommunityItem {
  id: string;
  number: number | null;
  type: CommunityItemType;
  status: CommunityItemStatus;
  title: string;
  excerpt: string;
  module: string | null;
  url: string | null;
  votes: number;
  comments: number;
  created: string | null;
  updated: string | null;
  closed: string | null;
  release_version: string | null;
  release_url: string | null;
  /** Site topic key; the community page opens it at `?t=<key>`. */
  key: string | null;
}

export interface CommunityFeed {
  state: CommunityFeedState;
  generated: string | null;
  community_url: string;
  /** True once the site's vote API exists and the backend relays it. */
  vote_in_app: boolean;
  items: CommunityItem[];
}

export const COMMUNITY_FEED_KEY = ['community', 'feed'] as const;

export function fetchCommunityFeed(): Promise<CommunityFeed> {
  return apiGet<CommunityFeed>('/v1/community/feed/');
}

const SHIPPED_LIMIT = 30;
const OPEN: ReadonlySet<CommunityItemStatus> = new Set(['new', 'planned', 'in_progress']);

function time(s: string | null): number {
  const n = s ? Date.parse(s) : NaN;
  return Number.isNaN(n) ? 0 : n;
}

/** Rows of one tab: open ideas by votes, open questions by activity, shipped by close date. */
export function selectTab(items: CommunityItem[], tab: CommunityTab, query = ''): CommunityItem[] {
  const q = query.trim().toLowerCase();
  const match = (i: CommunityItem) =>
    !q || i.title.toLowerCase().includes(q) || (i.module ?? '').toLowerCase().includes(q);
  if (tab === 'ideas') {
    return items
      .filter((i) => i.type === 'idea' && OPEN.has(i.status) && match(i))
      .sort((a, b) => b.votes - a.votes || time(b.updated) - time(a.updated));
  }
  if (tab === 'questions') {
    return items
      .filter((i) => i.type === 'question' && (OPEN.has(i.status) || i.status === 'answered') && match(i))
      .sort((a, b) => time(b.updated) - time(a.updated));
  }
  return items
    .filter((i) => i.status === 'shipped' && match(i))
    .sort((a, b) => time(b.closed ?? b.updated) - time(a.closed ?? a.updated))
    .slice(0, SHIPPED_LIMIT);
}

/** Where a user votes or replies: the topic on the community page, else its source page. */
export function topicUrl(item: CommunityItem): string {
  if (item.key) return `${COMMUNITY_URL}?${new URLSearchParams({ t: item.key })}`;
  return item.url ?? `${COMMUNITY_URL}?product=erp`;
}

export { useCommunityDrawer } from '@/shared/lib/communityDrawer';
