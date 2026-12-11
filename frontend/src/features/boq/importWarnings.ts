// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The lines an import result dialog shows under its counts: the server's
 * `warnings` (worded by `importIssueText`) and, for an IFC model, the
 * `quantity_warnings` it raised for quantities of zero or below that were not
 * carried into the elements.
 */

import { importIssueText, type ImportIssue } from './importIssueText';

type Translate = (key: string, opts?: Record<string, unknown>) => string;

export interface QuantityWarning {
  element_id?: number | string;
  set?: string;
  quantity: string;
  value?: number;
  reason: 'zero' | 'negative' | string;
}

export interface ImportWarningSource {
  warnings?: ImportIssue[];
  quantity_warnings?: QuantityWarning[];
}

export function quantityWarningText(w: QuantityWarning, t: Translate): string {
  const key = w.reason === 'negative' ? 'negative' : 'zero';
  return t(`boq.import_issue.quantity_${key}`, {
    defaultValue:
      key === 'negative'
        ? '{{quantity}} ({{set}}) is negative and was left out of the quantities'
        : '{{quantity}} ({{set}}) is zero and was left out of the quantities',
    quantity: w.quantity,
    set: w.set ?? '-',
  });
}

/** One text line per warning, at most `limit`, then a line counting the rest. */
export function importWarningLines(
  source: ImportWarningSource,
  t: Translate,
  formatNumber: (value: number) => string = String,
  limit = 5,
): string[] {
  const lines = [
    ...(source.warnings ?? []).filter((w) => w.severity !== 'info').map((w) => importIssueText(w, t, formatNumber)),
    ...(source.quantity_warnings ?? []).map((w) => quantityWarningText(w, t)),
  ].filter((line) => line.trim() !== '');
  if (lines.length <= limit) return lines;
  const rest = lines.length - limit;
  return [
    ...lines.slice(0, limit),
    t('boq.import_issue.more', { defaultValue: 'and {{count}} more', count: rest }),
  ];
}
