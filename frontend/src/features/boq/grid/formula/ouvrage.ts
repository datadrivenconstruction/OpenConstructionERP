// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Lines of a BIM-linked section (Issue #592). A section may carry model
 * elements; a line under it takes its quantity from them with its own
 * formula, and may impose a value for a variable the model lacks. These
 * helpers mirror the backend: the nearest ancestor with elements wins, plain
 * sub-sections in between are transparent, an imposed value wins over the
 * element's own value, and an element lacking a variable is left out (never
 * counted as 0).
 */
import { buildElementVars, normalizeVarName } from './elementFormula';
import { previewFormula, type FormulaElementInput, type FormulaPreview } from './linkedFormula';
import type { QuantityAggregation, QuantityLink } from '../../api';

export interface OuvragePosition {
  id: string;
  parent_id?: string | null;
  cad_element_ids?: unknown;
  cad_model_id?: string | null;
  ordinal?: string;
  description?: string;
}

/** Element ids a position carries (non-empty strings only). */
export function elementIdsOf(position: OuvragePosition | null | undefined): string[] {
  const raw = position?.cad_element_ids;
  return Array.isArray(raw) ? raw.filter((x): x is string => typeof x === 'string' && x.length > 0) : [];
}

/** Nearest ancestor linked to model elements, or null. */
export function findBimAncestor(
  positions: OuvragePosition[],
  positionId: string,
): OuvragePosition | null {
  const byId = new Map(positions.map((p) => [p.id, p]));
  const seen = new Set<string>([positionId]);
  let parentId = byId.get(positionId)?.parent_id ?? null;
  while (parentId && !seen.has(parentId)) {
    seen.add(parentId);
    const parent = byId.get(parentId);
    if (!parent) return null;
    if (elementIdsOf(parent).length > 0) return parent;
    parentId = parent.parent_id ?? null;
  }
  return null;
}

const FUNC_RE = /([A-Za-z_][A-Za-z0-9_]*)\s*\(/g;
const IDENT_RE = /[A-Za-z_][A-Za-z0-9_]*/g;

/** Variable names a formula reads, in first-seen order (function names excluded). */
export function formulaVariables(formula: string): string[] {
  const text = formula.trim().replace(/^=/, '');
  const funcs = new Set<string>();
  for (const m of text.matchAll(FUNC_RE)) funcs.add(m[1]!);
  const out: string[] = [];
  for (const m of text.matchAll(IDENT_RE)) {
    const name = m[0];
    const prev = text[m.index! - 1];
    // Part of a number such as 1e3 or 2.5e-2.
    if (prev && /[0-9.]/.test(prev)) continue;
    if (funcs.has(name) || out.includes(name)) continue;
    out.push(name);
  }
  return out;
}

/** Parse an imposed value typed by the user ("3", "2,5"); null when not a number. */
export function parseImposedValue(text: string): string | null {
  const cleaned = text.trim().replace(/\s/g, '').replace(',', '.');
  if (!/^[+-]?(\d+(\.\d+)?|\.\d+)$/.test(cleaned)) return null;
  return cleaned;
}

/**
 * The element as a formula sees it once the imposed values are applied: an
 * imposed variable wins over any key of the element that normalises to it.
 */
export function withOverrides(
  element: FormulaElementInput,
  overrides: Record<string, string>,
): FormulaElementInput {
  const names = Object.keys(overrides);
  if (names.length === 0) return element;
  const imposed = new Set(names);
  const keep = (source: Record<string, unknown> | null | undefined) =>
    Object.fromEntries(Object.entries(source ?? {}).filter(([k]) => !imposed.has(normalizeVarName(k))));
  return {
    ...element,
    quantities: { ...overrides, ...keep(element.quantities) },
    properties: keep(element.properties),
  };
}

export function previewWithOverrides(
  formula: string,
  aggregation: QuantityAggregation,
  elements: FormulaElementInput[],
  overrides: Record<string, string>,
): FormulaPreview {
  return previewFormula(
    formula,
    aggregation,
    elements.map((el) => withOverrides(el, overrides)),
  );
}

export interface VariableCoverage {
  name: string;
  /** Elements whose model data carries a numeric value for it. */
  fromModel: number;
  total: number;
  /** The imposed value, when there is one. */
  imposed: string | null;
}

/** Per formula variable: how many elements the model answers, and any imposed value. */
export function variableCoverage(
  formula: string,
  elements: FormulaElementInput[],
  overrides: Record<string, string>,
): VariableCoverage[] {
  const vars = elements.map((el) => buildElementVars(el.quantities, el.properties));
  return formulaVariables(formula).map((name) => ({
    name,
    fromModel: vars.filter((v) => v.has(name)).length,
    total: elements.length,
    imposed: overrides[name] ?? null,
  }));
}

export type LinkWarning =
  | { kind: 'missing'; leftOut: number; total: number; variables: string[] }
  | { kind: 'lost' };

/** The warning a link's last health calls for, or null when it is clean. */
export function linkWarning(link: Pick<QuantityLink, 'health' | 'element_source'>): LinkWarning | null {
  const h = link.health;
  if (!h) return null;
  if (link.element_source === 'inherit' && !h.ancestor_has_elements) return { kind: 'lost' };
  if (h.left_out > 0) {
    return { kind: 'missing', leftOut: h.left_out, total: h.left_out + h.kept, variables: h.missing_variables ?? [] };
  }
  return null;
}

/** Warnings per position id, and per section the number of lines under it that warn. */
export function warningsByPosition(
  positions: OuvragePosition[],
  links: QuantityLink[],
): { lines: Map<string, LinkWarning>; sections: Map<string, number> } {
  const lines = new Map<string, LinkWarning>();
  for (const link of links) {
    const w = linkWarning(link);
    if (w && !lines.has(link.position_id)) lines.set(link.position_id, w);
  }
  const byId = new Map(positions.map((p) => [p.id, p]));
  const sections = new Map<string, number>();
  for (const positionId of lines.keys()) {
    const seen = new Set<string>([positionId]);
    let parentId = byId.get(positionId)?.parent_id ?? null;
    while (parentId && !seen.has(parentId)) {
      seen.add(parentId);
      sections.set(parentId, (sections.get(parentId) ?? 0) + 1);
      parentId = byId.get(parentId)?.parent_id ?? null;
    }
  }
  return { lines, sections };
}

/** Body for creating an inherit link. */
export function buildInheritLinkPayload(
  formula: string,
  aggregation: QuantityAggregation,
  overrides: Record<string, string>,
  replaceOwn: boolean,
) {
  return {
    element_source: 'inherit' as const,
    projection_mode: 'formula' as const,
    formula: formula.trim(),
    aggregation,
    target_field: 'quantity' as const,
    variable_overrides: overrides,
    ...(replaceOwn ? { replace_own: true } : {}),
  };
}
