/** Parent a dragged position takes when dropped on `over`; null = root level. */
export function resolveDropParent(
  over: { _isSection?: boolean; id?: string; parent_id?: string | null } | undefined,
  closestSectionAbove: string | null,
): string | null {
  if (!over) return closestSectionAbove;
  if (over._isSection) return over.id ?? closestSectionAbove;
  // A real position row: join its level, which may be the root (null).
  if (over.id && !('_isResource' in over)) return over.parent_id ?? null;
  return closestSectionAbove;
}
