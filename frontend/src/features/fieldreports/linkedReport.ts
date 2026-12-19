import type { FieldReport } from './api';

/**
 * Open the report a deep link points at. A link to a report that is gone must
 * say so rather than leave the page looking as if nothing was asked for.
 */
export async function openLinkedReport(
  fetchReport: (id: string) => Promise<FieldReport>,
  id: string,
  handlers: { onFound: (report: FieldReport) => void; onMissing: () => void; isAlive: () => boolean },
): Promise<void> {
  try {
    const report = await fetchReport(id);
    if (handlers.isAlive()) handlers.onFound(report);
  } catch {
    if (handlers.isAlive()) handlers.onMissing();
  }
}
