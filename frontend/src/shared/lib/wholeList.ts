// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Read a list route to its last row.
 *
 * Many list routes answer with a bare array of 50 or 100 rows and no word on
 * the rest, so a page that asks once shows a cut register as a complete one.
 * For registers and pickers that need all their rows at once; one that can run
 * to thousands pages with `usePagedList` instead.
 */
import { apiGet, type Page } from './api';
import { fetchAllPages } from './apiHelpers';

/** Every row behind `path`. The route has to take `offset` and a `limit` of at least `pageSize`. */
export async function apiGetWholeList<T extends { id: string }>(path: string, pageSize = 100): Promise<T[]> {
  const base = `${path}${path.includes('?') ? '&' : '?'}`;
  const { items } = await fetchAllPages<T>(
    (offset, limit) => apiGet<T[] | { items: T[] }>(`${base}limit=${limit}${offset > 0 ? `&offset=${offset}` : ''}`),
    { pageSize },
  );
  return distinctById(items);
}

/** Most rows a page reads into the browser at once. Past it the notice still names the true total. */
const WHOLE_PAGE_CEILING = 2000;

/** Every row of a paged route as one page with the true total, for a page that searches or sums the rows it holds. */
export async function fetchWholePage<T extends { id: string }>(
  fetchPage: (offset: number, limit: number) => Promise<Page<T>>,
  pageSize = 100,
): Promise<Page<T>> {
  const read = await fetchAllPages<T>(fetchPage, { pageSize, ceiling: WHOLE_PAGE_CEILING });
  const items = distinctById(read.items);
  // Nothing was cut unless the ceiling was hit, whatever a moving total said.
  const total = read.truncated ? Math.max(read.total ?? 0, items.length) : items.length;
  return { items, total, offset: 0, limit: items.length };
}

/** A row added between two reads shifts the next page by one, so it can come twice. */
function distinctById<T extends { id: string }>(rows: T[]): T[] {
  const seen = new Set<string>();
  return rows.filter((row) => !seen.has(row.id) && seen.add(row.id));
}
