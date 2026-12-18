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

/** The parts of a line item a person can edit. Amounts arrive from the server as decimal strings. */
export interface ItemFields {
  description: string;
  change_type: string;
  original_quantity: number | string;
  new_quantity: number | string;
  original_rate: number | string;
  new_rate: number | string;
  unit: string;
}

/**
 * What an edit changed, and nothing else: an amount left alone is not sent, so
 * a figure with more digits than the form shows is never rewritten by it.
 */
export function changedItemFields(before: ItemFields, after: ItemFields): Partial<ItemFields> {
  const changed: Partial<Record<keyof ItemFields, number | string>> = {};
  for (const key of Object.keys(after) as (keyof ItemFields)[]) {
    const was = before[key];
    const now = after[key];
    const same = typeof now === 'number' ? Number(was) === now : was === now;
    if (!same) changed[key] = now;
  }
  return changed as Partial<ItemFields>;
}
