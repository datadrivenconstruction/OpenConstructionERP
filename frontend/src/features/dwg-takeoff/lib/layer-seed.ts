/**
 * The visible-layer set to seed when a drawing opens, or null to wait.
 *
 * The seed must come from the unfiltered entity fetch. Annotations load
 * faster than a large drawing's entities, so on a reopen the roster can
 * already hold the markup layer alone; seeding from that made the server
 * filter the drawing to one layer and only block members came back.
 */
export function seedVisibleLayerNames(
  entitiesLoaded: boolean,
  roster: readonly { name: string }[],
  fetched: readonly { name: string }[],
): Set<string> | null {
  if (!entitiesLoaded) return null;
  const names = new Set<string>();
  for (const l of roster) names.add(l.name);
  for (const l of fetched) names.add(l.name);
  return names.size > 0 ? names : null;
}
