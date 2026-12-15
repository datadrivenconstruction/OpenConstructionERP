/** Presentation model of a revision analysis: status order, colours, grouping, filtering. */
import { compareNames } from '@/shared/lib/collator';
import type { ChangeStatus, MeasurementChange } from '../api';

export const STATUS_ORDER: ChangeStatus[] = ['removed', 'moved', 'affected', 'unchanged'];

/** Token classes per status. Colour is never the only carrier: each status also has an icon and a label. */
export const STATUS_TONE: Record<ChangeStatus, { dot: string; text: string; stroke: string }> = {
  removed: { dot: 'bg-semantic-error', text: 'text-semantic-error', stroke: 'rgb(var(--oe-semantic-error-ch, 220 38 38))' },
  moved: { dot: 'bg-oe-blue', text: 'text-oe-blue', stroke: 'rgb(var(--oe-blue-ch, 0 113 227))' },
  affected: { dot: 'bg-semantic-warning', text: 'text-semantic-warning', stroke: 'rgb(var(--oe-semantic-warning-ch, 217 119 6))' },
  unchanged: { dot: 'bg-content-tertiary', text: 'text-content-tertiary', stroke: 'rgb(var(--oe-content-tertiary-ch, 120 120 128))' },
};

export interface Grouped {
  status: ChangeStatus;
  items: MeasurementChange[];
}

/** Changes grouped by status in review order; empty groups dropped, items by page then label. */
export function groupChanges(changes: MeasurementChange[], hideUnchanged: boolean): Grouped[] {
  const out: Grouped[] = [];
  for (const status of STATUS_ORDER) {
    if (hideUnchanged && status === 'unchanged') continue;
    const items = changes
      .filter((c) => c.status === status)
      .sort(
        (a, b) =>
          a.page_old - b.page_old ||
          compareNames(a.label, b.label) ||
          (a.measurement_id < b.measurement_id ? -1 : a.measurement_id > b.measurement_id ? 1 : 0),
      );
    if (items.length) out.push({ status, items });
  }
  return out;
}

/** A change that needs a person: anything but an intact measurement on verified linework. */
export const needsAttention = (c: MeasurementChange): boolean =>
  c.status !== 'unchanged' || c.basis === 'none';

/** Page-space region to show for a change: its changed region, else the bounds of its points. */
export function regionOf(c: MeasurementChange): number[] | null {
  if (c.regions && c.regions.length) return c.regions[0] ?? null;
  if (!c.points_after.length) return null;
  const xs = c.points_after.map((p) => p.x);
  const ys = c.points_after.map((p) => p.y);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

export const isClosedType = (t?: string): boolean => t === 'area' || t === 'volume';

/** Signed number string for a delta ("+4", "-1.5", "0"). */
export function signed(value: string | number, digits = 2): string {
  const n = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(n)) return '-';
  const fixed = n.toFixed(digits).replace(/\.?0+$/, '');
  const text = fixed === '-0' || fixed === '' ? '0' : fixed;
  return n > 0 && !text.startsWith('+') ? `+${text}` : text;
}
