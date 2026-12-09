// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Lines priced from a model carry `metadata.provenance` of kind `model_pricing`:
 * the elements behind the quantity, the cost row behind the rate, the mapping
 * (rule) with its content version and the engine that computed both. This
 * reads that record into one shape the side panel renders; anything else is null.
 */
import { fmtList } from '@/shared/lib/formatters';

export interface LineCostRow {
  costItemId: string;
  code: string;
  unit: string;
  rate: string;
  currency: string;
  database: string;
  version: string | null;
  priceDate: string | null;
  conversion: string | null;
}

export interface LineProvenance {
  modelId: string | null;
  elementIds: string[];
  elementCount: number;
  quantityFormula: string;
  contributing: number;
  missingCount: number;
  costRow: LineCostRow | null;
  rule: { code: string; version: string; unit: string; quantityKey: string | null; select: unknown };
  engine: string;
  inputHash: string;
  flags: string[];
}

type Rec = Record<string, unknown>;

const str = (v: unknown): string => (typeof v === 'string' ? v : typeof v === 'number' ? String(v) : '');
const num = (v: unknown): number => (typeof v === 'number' && Number.isFinite(v) ? v : 0);
const obj = (v: unknown): Rec | null => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Rec) : null);

export function lineProvenance(p: { metadata?: Record<string, unknown> | null }): LineProvenance | null {
  const meta = obj(p.metadata);
  const prov = obj(meta?.provenance);
  if (!prov || prov.kind !== 'model_pricing') return null;
  const rule = obj(prov.rule) ?? {};
  const qty = obj(prov.quantity) ?? {};
  const row = obj(prov.cost_row);
  const conv = obj(row?.unit_conversion);
  const ids = Array.isArray(prov.element_ids)
    ? prov.element_ids.filter((x): x is string => typeof x === 'string' && x.length > 0)
    : [];
  const flags = Array.isArray(meta?.model_pricing_flags)
    ? (meta.model_pricing_flags as unknown[]).filter((x): x is string => typeof x === 'string')
    : [];
  return {
    modelId: str(prov.bim_model_id) || null,
    elementIds: ids,
    elementCount: num(prov.element_count) || ids.length,
    quantityFormula: str(qty.formula),
    contributing: num(qty.contributing),
    missingCount: num(qty.missing_count),
    costRow: row
      ? {
          costItemId: str(row.cost_item_id),
          code: str(row.code),
          unit: str(row.unit),
          rate: str(row.rate),
          currency: str(row.currency),
          database: str(row.database),
          version: str(row.version) || null,
          priceDate: str(row.price_date) || null,
          conversion: conv ? str(conv.text) || null : null,
        }
      : null,
    rule: {
      code: str(rule.code),
      version: str(rule.version),
      unit: str(rule.unit),
      quantityKey: str(rule.quantity_key) || null,
      select: rule.select ?? null,
    },
    engine: str(prov.engine),
    inputHash: str(prov.input_hash),
    flags,
  };
}

/** Every link a reviewer needs is present: elements, rule and version, engine; and a cost row when priced. */
export function isProvenanceComplete(lp: LineProvenance, priced: boolean): boolean {
  const base = lp.elementIds.length > 0 && !!lp.rule.code && !!lp.rule.version && !!lp.engine && !!lp.inputHash;
  return priced ? base && !!lp.costRow?.costItemId && !!lp.costRow.database && !!lp.costRow.rate : base;
}

/** One-line reading of a selector, e.g. "ifc_class: IfcWall · Width ge 0.2". */
export function describeSelect(sel: unknown): string {
  const s = obj(sel);
  if (!s) return '';
  const parts: string[] = [];
  for (const [k, v] of Object.entries(s)) {
    if (k === 'where' && Array.isArray(v)) {
      for (const p of v) {
        const w = obj(p);
        if (w) parts.push(`${str(w.field)} ${str(w.op)} ${Array.isArray(w.value) ? fmtList(w.value.map(str)) : str(w.value)}`);
      }
    } else if (k === 'any_of' && Array.isArray(v)) {
      parts.push(`any of (${v.map(describeSelect).join(' | ')})`);
    } else if (Array.isArray(v)) {
      parts.push(`${k}: ${fmtList(v.map(str))}`);
    } else {
      parts.push(`${k}: ${str(v)}`);
    }
  }
  return parts.join(' · ');
}
