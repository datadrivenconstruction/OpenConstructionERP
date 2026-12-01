// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Pure helpers of the document tables panel: which documents carry tables,
 * the first guess of a column mapping, and whether a diff changed anything.
 */

import type { ColumnKind, DiffResult, PushTarget, TableColumn } from './api';

export const BOQ_FIELDS = ['ordinal', 'description', 'unit', 'quantity', 'unit_rate'] as const;
export const REQUIREMENT_FIELDS = [
  'entity',
  'attribute',
  'constraint_type',
  'constraint_value',
  'unit',
  'category',
  'source_ref',
] as const;
export const PROCUREMENT_FIELDS = ['description', 'unit', 'quantity', 'unit_rate'] as const;

/** Mappable fields of each push target, and the ones a row cannot go without. */
export const TARGET_FIELDS: Record<PushTarget, readonly string[]> = {
  boq: BOQ_FIELDS,
  requirements: REQUIREMENT_FIELDS,
  procurement: PROCUREMENT_FIELDS,
};
export const TARGET_REQUIRED: Record<PushTarget, readonly string[]> = {
  boq: ['ordinal', 'unit', 'quantity'],
  requirements: ['entity', 'attribute'],
  procurement: ['description', 'quantity'],
};

/** True for the documents the extractor reads: PDF, XLSX/XLSM and CSV/TSV. */
export function isTableSource(name: string, mime: string | null | undefined): boolean {
  const lower = (name || '').toLowerCase();
  if ((mime || '') === 'application/pdf') return true;
  return /\.(pdf|xlsx|xlsm|csv|tsv)$/.test(lower);
}

// Header words per target field. Language words a schedule prints, matched
// case-insensitively on the whole header or its first word.
const HINTS: Record<string, string[]> = {
  ordinal: ['pos', 'pos.', 'item', 'no', 'no.', 'nr', 'nr.', '#', 'code', 'ordinal', 'поз', 'поз.', '№', 'n°', 'oz', 'lp'],
  description: ['description', 'text', 'beschreibung', 'bezeichnung', 'kurztext', 'наименование', 'описание', 'désignation', 'descripción', 'name'],
  quantity: ['qty', 'quantity', 'menge', 'кол-во', 'количество', 'quantité', 'cantidad', 'qté', 'count'],
  unit_rate: ['rate', 'unit rate', 'price', 'unit price', 'ep', 'einheitspreis', 'цена', 'prix', 'precio'],
  entity: ['entity', 'element', 'category', 'class'],
  attribute: ['attribute', 'property', 'parameter'],
  constraint_value: ['value', 'requirement', 'wert'],
};

/** A first mapping guess from the table's headers and column kinds; the user corrects it. */
export function guessMapping(columns: TableColumn[], fields: readonly string[]): Record<string, string> {
  const out: Record<string, string> = {};
  const used = new Set<string>();
  const pick = (field: string, header: string) => {
    if (!out[field] && !used.has(header)) {
      out[field] = header;
      used.add(header);
    }
  };
  for (const field of fields) {
    if (field === 'unit') {
      const unit = columns.find((c) => c.kind === ('unit' as ColumnKind));
      if (unit) pick(field, unit.header);
      continue;
    }
    const hints = HINTS[field] ?? [];
    const hit = columns.find((c) => {
      const h = c.header.trim().toLowerCase();
      return hints.includes(h) || hints.includes(h.split(/[\s/]+/)[0] ?? '');
    });
    if (hit) pick(field, hit.header);
  }
  if (fields.includes('quantity') && !out.quantity) {
    const firstNumber = columns.find((c) => c.kind === 'number' && !used.has(c.header));
    if (firstNumber) pick('quantity', firstNumber.header);
  }
  return out;
}

/** True when a diff has nothing to store. */
export function diffIsEmpty(diff: DiffResult | null | undefined): boolean {
  if (!diff) return true;
  return diff.empty || Object.values(diff.totals ?? {}).every((n) => !n);
}
