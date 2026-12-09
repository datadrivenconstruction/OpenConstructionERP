// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Server state of the agent-proposals surface. Both hooks read the same
 * `/v1/erp_chat/actions/` list the chat uses, narrowed to `source=mcp`, and
 * share its query-key root, so an approve or reject anywhere refreshes them.
 */
import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ApiError } from '@/shared/lib/api';
import {
  chatActionKeys,
  listChatActions,
  useChatActionsList,
  useLiveChatActions,
  type ChatAction,
  type ChatActionCounts,
  type ChatActionListFilters,
} from '@/features/erp-chat/actions';
import { tabStatuses, type ProposalTab } from './helpers';

/** The most proposals one view loads; the tab counters still show the true totals. */
export const PROPOSAL_PAGE_LIMIT = 100;

const COUNT_FILTERS: ChatActionListFilters = { source: 'mcp', status: 'proposed', limit: 1 };

/** Header badge: how many agent proposals wait for a decision. Light polling, paused in a hidden tab. */
export function useAgentProposalCount(): { count: number; hidden: boolean } {
  const q = useQuery({
    queryKey: chatActionKeys.list(COUNT_FILTERS),
    queryFn: () => listChatActions(COUNT_FILTERS),
    staleTime: 15_000,
    refetchOnWindowFocus: true,
    refetchInterval: 60_000,
    retry: (n, err) => !(err instanceof ApiError && err.status >= 400 && err.status < 500) && n < 1,
  });
  const denied = q.error instanceof ApiError && (q.error.status === 401 || q.error.status === 403 || q.error.status === 404);
  return { count: q.data?.counts.proposed ?? 0, hidden: denied };
}

export interface AgentProposalsView {
  items: ChatAction[];
  counts: ChatActionCounts | null;
  total: number;
  isLoading: boolean;
  isError: boolean;
  error: unknown;
  refetch: () => void;
  isFetching: boolean;
}

const NO_ITEMS: ChatAction[] = [];

/** The proposals of one tab, with the freshest known copy of every row. */
export function useAgentProposals(tab: ProposalTab, enabled: boolean): AgentProposalsView {
  const filters = useMemo<ChatActionListFilters>(() => {
    const status = tabStatuses(tab);
    return { source: 'mcp', ...(status ? { status } : {}), limit: PROPOSAL_PAGE_LIMIT };
  }, [tab]);
  const q = useChatActionsList(filters, { enabled });
  const items = useLiveChatActions(q.data?.items ?? NO_ITEMS);
  // A row decided elsewhere in this window can no longer belong to the tab it was listed under.
  const allowed = tabStatuses(tab);
  const visible = useMemo(() => (allowed ? items.filter((a) => allowed.includes(a.status)) : items), [items, allowed]);
  return {
    items: visible,
    counts: q.data?.counts ?? null,
    total: q.data?.total ?? 0,
    isLoading: q.isLoading,
    isError: q.isError,
    error: q.error,
    refetch: () => void q.refetch(),
    isFetching: q.isFetching,
  };
}
