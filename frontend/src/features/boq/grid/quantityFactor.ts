// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Quantity factor on a line: priced quantity = net quantity x factor.
 * Resolution mirrors the backend (app/modules/boq/quantity_factor.py):
 * the line's own factor, then the nearest section's, then the bill default, then 1.
 * The server computes the priced quantity; this only explains it in the grid.
 */
import { parseDecimalInput } from '@/shared/lib/parseDecimal';

export type QuantityFactorSource = 'position' | 'section' | 'boq' | 'default';

export interface FactorRow {
  id: string;
  parent_id?: string | null;
  net_quantity?: string | null;
  quantity_factor?: string | null;
}

export interface EffectiveFactor {
  factor: string;
  source: QuantityFactorSource;
}

const isSet = (v: unknown): v is string | number =>
  v !== null && v !== undefined && String(v).trim() !== '' && Number.isFinite(Number(v));

/** Effective factor of one line and where it came from. */
export function effectiveQuantityFactor(
  row: FactorRow,
  byId: Map<string, FactorRow>,
  boqFactor: string | null | undefined,
): EffectiveFactor {
  if (isSet(row.quantity_factor)) return { factor: String(row.quantity_factor), source: 'position' };
  const seen = new Set<string>();
  let parentId = row.parent_id ?? null;
  while (parentId && !seen.has(parentId)) {
    seen.add(parentId);
    const parent = byId.get(parentId);
    if (!parent) break;
    if (isSet(parent.quantity_factor)) return { factor: String(parent.quantity_factor), source: 'section' };
    parentId = parent.parent_id ?? null;
  }
  if (isSet(boqFactor)) return { factor: String(boqFactor), source: 'boq' };
  return { factor: '1', source: 'default' };
}

/** True when any line is priced with a factor other than 1: the grid then shows the factor columns. */
export function hasActiveQuantityFactor(rows: FactorRow[], boqFactor: string | null | undefined): boolean {
  const byId = new Map(rows.map((r) => [r.id, r]));
  return rows.some((r) => {
    if (isSet(r.quantity_factor) && Number(r.quantity_factor) !== 1) return true;
    return isSet(r.net_quantity) && Number(effectiveQuantityFactor(r, byId, boqFactor).factor) !== 1;
  });
}

/**
 * Parses a typed factor. Empty clears it (inherit), returns `null`;
 * anything outside (0, 10] or not a number returns `undefined` (reject the edit).
 */
export function parseFactorInput(raw: unknown): string | null | undefined {
  const text = String(raw ?? '').trim();
  if (text === '') return null;
  const value = typeof raw === 'number' ? raw : parseDecimalInput(text);
  if (value === null || !Number.isFinite(value) || value <= 0 || value > 10) return undefined;
  return String(value);
}
