/**
 * The visible-layer set to seed when a drawing opens, or null to wait.
 *
 * The seed must come from a settled, unfiltered fetch that actually holds the
 * drawing. Two reads look loaded and are not: the markups alone (annotations
 * load faster than a large drawing), and an empty list cached while the file
 * was still converting, which React Query serves on a reopen while it
 * refetches. Seeding from either made the server filter the drawing to the
 * markup layer, and only block members (exempt from the filter) came back.
 */
export function seedVisibleLayerNames(
  fetch: { settled: boolean; drawingEntities: number },
  roster: readonly { name: string }[],
  fetched: readonly { name: string }[],
): Set<string> | null {
  if (!fetch.settled || fetch.drawingEntities === 0) return null;
  const names = new Set<string>();
  for (const l of roster) names.add(l.name);
  for (const l of fetched) names.add(l.name);
  return names.size > 0 ? names : null;
}

/**
 * Layers to ask the server for. Only a set seeded for this very drawing
 * filters; anything else (no seed yet, or one left over from the drawing open
 * before) fetches the whole drawing, because a filter naming another drawing's
 * layers returns block members only and paints an empty sheet.
 */
export function layersToRequest(
  visible: ReadonlySet<string>,
  seededFor: string | null,
  drawingId: string | null,
): string[] {
  if (!drawingId || seededFor !== drawingId) return [];
  return Array.from(visible).sort();
}

/** Virtual layers of the marks that appeared since `known`, e.g. the ones an accepted chat drawing wrote. */
export function layersOfNewMarks(
  known: ReadonlySet<string>,
  marks: readonly { id: string; layer_name?: string | null }[],
): string[] {
  return [...new Set(marks.filter((m) => !known.has(m.id)).map((m) => m.layer_name || 'USER_MARKUP'))];
}
