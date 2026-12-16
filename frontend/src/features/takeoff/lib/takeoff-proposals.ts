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
