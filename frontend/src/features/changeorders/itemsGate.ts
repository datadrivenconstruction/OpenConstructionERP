/**
 * Line items of a change order are written only while it is a draft (the
 * server refuses them once it is under review). A contract is never needed to
 * add a line: it only matters later, when an approval revises the contract's value.
 */
export function itemsAreEditable(status: string): boolean {
  return status === 'draft';
}

/** The sentence shown in place of the item controls when they are locked, `null` when editable. */
export function itemsLockedReason(status: string): 'under_review' | 'closed' | null {
  if (itemsAreEditable(status)) return null;
  return status === 'submitted' ? 'under_review' : 'closed';
}
