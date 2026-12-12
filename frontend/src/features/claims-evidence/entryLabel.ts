import type { EvidenceEntry } from './types';

/** `boq.boq.created` -> `Boq Boq Created`. */
export function humanize(token: string): string {
  return (token || '')
    .replace(/[_.-]+/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase())
    .trim();
}

/**
 * The activity log sends the raw event name as both kind and title when the
 * row has no entity type; show a readable label, never the dotted token.
 */
export function entryTitle(
  entry: Pick<EvidenceEntry, 'kind' | 'title'>,
  kindLabel: string,
): string {
  const title = (entry.title || '').trim();
  if (!title || title === entry.kind || title.split(/\s+/).some((w) => /^[a-z0-9_]+(\.[a-z0-9_]+)+$/.test(w))) return kindLabel;
  return title;
}
