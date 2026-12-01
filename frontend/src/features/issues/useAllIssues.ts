// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Unified Issue Hub - data hook.
//
// Reads the server-side register (`GET /v1/issues/`): the union of every issue
// source, filtered, counted, sorted and paged on the server with each source
// gated by the caller's own read permission. The return shape is the one the
// hub used when it fanned out to each module itself, plus the register's
// counts, total and the working week the "due this week" filter used.

import { useMemo } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';

import { fetchIssueRegister, type IssueCounts, type IssueFilters } from './api';
import {
  ALL_ISSUE_SOURCES,
  fromRegisterRow,
  type IssueSource,
  type IssueSortKey,
  type UnifiedIssue,
} from './issueSources';

/* --- Return shape --------------------------------------------------------- */

export type SourceStatus = 'ok' | 'error' | 'disabled';

export interface SourceState {
  source: IssueSource;
  /** Count of issues this source contributed to the filtered register. */
  count: number;
  status: SourceStatus;
  /** Error message when `status === 'error'`. */
  error?: string;
  /** The source hit its per-request row cap: its oldest rows are not counted. */
  truncated?: boolean;
}

export interface SourceWarning {
  source: IssueSource;
  message: string;
}

export interface UseAllIssuesResult {
  /** The current page of the filtered, sorted register. */
  issues: UnifiedIssue[];
  /** Issue count per source over the whole filtered set. */
  bySource: Record<IssueSource, number>;
  /** Per-source status. */
  sources: SourceState[];
  /** Non-fatal per-source failures (the page still renders the rest). */
  warnings: SourceWarning[];
  /** True while the first load runs. */
  isLoading: boolean;
  /** True when the register could not be read at all. */
  isError: boolean;
  /** Reload the register. */
  refetch: () => void;
  /** Rows in the filtered set (the page may hold fewer). */
  total: number;
  /** Counts over the filtered set, for the KPI strip and the chips. */
  counts: IssueCounts | null;
  /** The working week "due this week" means, per the project's country preset. */
  week: { start: string; end: string } | null;
}

/** Display order for the per-source chips + state list. */
export const SOURCE_ORDER: IssueSource[] = ALL_ISSUE_SOURCES;

export const PAGE_SIZE = 100;

function zeroBySource(): Record<IssueSource, number> {
  return Object.fromEntries(ALL_ISSUE_SOURCES.map((s) => [s, 0])) as Record<IssueSource, number>;
}

/* --- Hook ----------------------------------------------------------------- */

export function useAllIssues(
  projectId: string,
  sortKey: IssueSortKey = 'priority',
  filters: IssueFilters = {},
  page = 0,
): UseAllIssuesResult {
  const query = useQuery({
    queryKey: ['issues-register', projectId, sortKey, filters, page],
    queryFn: () =>
      fetchIssueRegister(projectId, filters, { sort: sortKey, offset: page * PAGE_SIZE, limit: PAGE_SIZE }),
    enabled: !!projectId,
    staleTime: 30_000,
    placeholderData: keepPreviousData,
  });

  return useMemo<UseAllIssuesResult>(() => {
    const data = query.data;
    const bySource = zeroBySource();
    for (const [k, v] of Object.entries(data?.counts.by_source ?? {})) {
      bySource[k as IssueSource] = v ?? 0;
    }
    const sources: SourceState[] = (data?.sources ?? []).map((s) => ({
      source: s.source,
      count: s.count,
      status: s.status,
      truncated: s.truncated,
      ...(s.status === 'error' ? { error: 'Could not load this source' } : {}),
    }));
    return {
      issues: (data?.items ?? []).map(fromRegisterRow),
      bySource,
      sources,
      warnings: sources
        .filter((s) => s.status === 'error')
        .map((s) => ({ source: s.source, message: s.error ?? '' })),
      isLoading: query.isLoading,
      isError: query.isError,
      refetch: () => void query.refetch(),
      total: data?.total ?? 0,
      counts: data?.counts ?? null,
      week: data ? { start: data.week_start, end: data.week_end } : null,
    };
  }, [query.data, query.isLoading, query.isError, query.refetch]);
}
