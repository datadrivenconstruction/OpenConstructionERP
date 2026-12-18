/**
 * Linking a measurement to an EXISTING bill position writes the measured
 * quantity (and sometimes unit / unit rate) over what the position holds.
 * This lists what would change so the person confirms it first; a position
 * with no quantity yet, or one that already agrees, needs no confirmation.
 *
 * Pure and React-free so it unit-tests on its own.
 */

export type LinkChangeField = 'quantity' | 'unit' | 'unit_rate';

export interface LinkChange {
  field: LinkChangeField;
  /** Position ordinal, set when one confirmation covers several positions. */
  ref?: string;
  /** Value the position holds now, formatted for display. */
  from: string;
  /** Value the link would write, formatted for display. */
  to: string;
}

export interface LinkValues {
  quantity?: number | string | null;
  /**
   * On the current values: the position's effective quantity factor. A link writes a net
   * quantity on a line in factor mode, so the priced quantity it would produce is net x factor,
   * the number the grid shows. Compared and displayed in that form.
   */
  factor?: number | string | null;
  unit?: string | null;
  unitRate?: number | string | null;
}

const round4 = (v: number): number => Math.round(v * 1e4) / 1e4;

function num(v: number | string | null | undefined): number | null {
  if (v === null || v === undefined || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

/** Effective factor of a line: its own, else as the server priced it (quantity / net quantity); 1 off factor mode. */
export function linkQuantityFactor(position: {
  quantity?: number | string | null;
  net_quantity?: string | null;
  quantity_factor?: string | null;
}): number {
  const net = num(position.net_quantity);
  const own = num(position.quantity_factor);
  if (net !== null && own !== null && own > 0) return own;
  const priced = num(position.quantity);
  return net !== null && net > 0 && priced !== null ? priced / net : 1;
}

const fmt = (n: number): string => String(round4(n));

/**
 * Values the link would overwrite. Empty when the position holds no quantity
 * (0 / empty: nothing to lose) or when every written value already equals the
 * current one. `next` fields left undefined are not written, so not compared.
 */
export function linkOverwriteChanges(current: LinkValues, next: LinkValues): LinkChange[] {
  const oldQty = num(current.quantity);
  if (oldQty === null || oldQty === 0) return [];
  const oldUnit = (current.unit ?? '').trim();
  const changes: LinkChange[] = [];

  const rawQty = num(next.quantity);
  const factor = num(current.factor) ?? 1;
  const newQty = rawQty === null ? null : rawQty * factor;
  if (newQty !== null && round4(newQty) !== round4(oldQty)) {
    changes.push({
      field: 'quantity',
      from: [fmt(oldQty), oldUnit].filter(Boolean).join(' '),
      to: [fmt(newQty), (next.unit ?? '').trim() || oldUnit].filter(Boolean).join(' '),
    });
  }

  const newUnit = (next.unit ?? '').trim();
  if (oldUnit && newUnit && oldUnit.toLowerCase() !== newUnit.toLowerCase()) {
    changes.push({ field: 'unit', from: oldUnit, to: newUnit });
  }

  const oldRate = num(current.unitRate);
  const newRate = num(next.unitRate);
  if (oldRate !== null && oldRate !== 0 && newRate !== null && round4(newRate) !== round4(oldRate)) {
    changes.push({ field: 'unit_rate', from: fmt(oldRate), to: fmt(newRate) });
  }
  return changes;
}
