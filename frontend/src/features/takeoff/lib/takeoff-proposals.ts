// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Proposals (AI or Recognize suggestions not yet accepted) live on a review
 * layer: they paint dashed, but no total, legend, page badge or BOQ export
 * may count them. Every such surface goes through `committedOnly`.
 */

export interface MaybeProposal {
  suggested?: boolean;
}

export function isProposal(m: MaybeProposal): boolean {
  return m.suggested === true;
}

export function committedOnly<T extends MaybeProposal>(list: ReadonlyArray<T>): T[] {
  return list.filter((m) => !isProposal(m));
}

/** Bucket key of the sidebar block that holds proposals apart from real groups. */
export const PROPOSALS_BUCKET = '\u0000proposals';

export function sidebarBucket(m: MaybeProposal & { group?: string }): string {
  return isProposal(m) ? PROPOSALS_BUCKET : m.group || 'General';
}

/**
 * What an export to the bill would do: `fresh` rows become new positions,
 * `linked` rows already feed a position and are left to "Update from takeoff".
 * Proposals, deductions and annotations are neither.
 */
export function exportSplit<T extends MaybeProposal & { linkedPositionId?: string; isDeduction?: boolean; type: string }>(
  list: ReadonlyArray<T>,
  isAnnotation: (type: string) => boolean,
): { fresh: number; linked: number } {
  let fresh = 0;
  let linked = 0;
  for (const m of committedOnly(list)) {
    if (isAnnotation(m.type) || m.isDeduction) continue;
    if (m.linkedPositionId) linked += 1;
    else fresh += 1;
  }
  return { fresh, linked };
}
