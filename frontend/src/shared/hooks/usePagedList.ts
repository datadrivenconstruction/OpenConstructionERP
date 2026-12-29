// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * A register read one page at a time, with the size of the whole of it.
 *
 * The page shows `items`, mounts `TruncationNotice` with `total` and
 * `loadMore`, and sends its search and filters to the server through
 * `fetchPage` (put them in `queryKey` too), so they read every record and not
 * only the loaded ones. `whole` is for figures drawn from the rows: while
 * `wantWhole` is on it reads on past the first page, up to `WHOLE_CEILING`.
 */
import { useCallback, useMemo } from 'react';
import { useInfiniteQuery, useQuery, type QueryKey } from '@tanstack/react-query';
import type { Page } from '@/shared/lib/api';
import { fetchAllPages } from '@/shared/lib/apiHelpers';

/** Rows per request, the most the list routes hand back. */
export const LIST_PAGE_SIZE = 100;

/** Most rows read into the browser for charts. */
export const WHOLE_CEILING = 2000;

interface PagedListOptions<P> {
  /** The first two parts name the list and its scope (project); the rest are filters. */
  queryKey: QueryKey;
  fetchPage: (offset: number, limit: number) => Promise<P>;
  enabled?: boolean;
  /** Also read the rest of the rows, for charts. */
  wantWhole?: boolean;
  refetchOnWindowFocus?: boolean;
}

export function usePagedList<T extends { id: string }, P extends Page<T> = Page<T>>({
  queryKey,
  fetchPage,
  enabled = true,
  wantWhole = false,
  refetchOnWindowFocus,
}: PagedListOptions<P>) {
  const query = useInfiniteQuery({
    queryKey,
    queryFn: ({ pageParam }) => fetchPage(pageParam, LIST_PAGE_SIZE),
    initialPageParam: 0,
    getNextPageParam: (last: P, pages: P[]) => {
      const loaded = pages.reduce((sum, page) => sum + page.items.length, 0);
      return last.items.length > 0 && loaded < last.total ? loaded : undefined;
    },
    enabled,
    refetchOnWindowFocus,
    // A new filter keeps the old rows until the answer is in; another project never does.
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[0] === queryKey[0] && previousQuery?.queryKey[1] === queryKey[1] ? previous : undefined,
  });

  const pages = query.data?.pages;
  const items = useMemo(() => distinct<T>(pages), [pages]);
  const total = pages?.[pages.length - 1]?.total ?? items.length;
  const hasMore = query.hasNextPage;

  const { fetchNextPage } = query;
  /** Read the next page, or with `until` page after page until it holds or the list ends. */
  const loadMore = useCallback(
    async (until?: (rows: T[]) => boolean) => {
      for (;;) {
        const answer = await fetchNextPage();
        if (answer.isError || !answer.hasNextPage || !until || until(distinct<T>(answer.data?.pages))) return;
      }
    },
    [fetchNextPage],
  );

  const wholeQuery = useQuery({
    queryKey: [...queryKey, 'whole'],
    queryFn: () => fetchAllPages<T>(fetchPage, { pageSize: LIST_PAGE_SIZE, ceiling: WHOLE_CEILING }),
    enabled: enabled && wantWhole && hasMore && !query.isPlaceholderData,
  });
  const read = wantWhole && hasMore ? wholeQuery.data?.items : undefined;
  const whole = read && read.length > items.length ? read : items;

  return {
    items,
    total,
    /** The first page as the server sent it, for what else its envelope carries. */
    firstPage: pages?.[0],
    whole,
    hasMore,
    loadMore,
    isLoadingMore: query.isFetchingNextPage || query.isPlaceholderData,
    isLoading: query.isLoading,
    // A later page that failed leaves the loaded rows on screen and the button in place.
    isError: query.isError && !query.isFetchNextPageError,
    error: query.error,
    refetch: query.refetch,
  };
}

/** The rows of every page once: a record added between two reads shifts the next page by one. */
function distinct<T extends { id: string }>(pages: Page<T>[] | undefined): T[] {
  const rows = new Map<string, T>();
  for (const page of pages ?? []) for (const row of page.items) if (!rows.has(row.id)) rows.set(row.id, row);
  return [...rows.values()];
}
