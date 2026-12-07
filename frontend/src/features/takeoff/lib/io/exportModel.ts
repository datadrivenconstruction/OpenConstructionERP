// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Pure helpers for the export dialog: request bodies and "what will be missing" notes. */

import type { ExportFormat, ExportScopeBody, Preflight } from './ioApi';

export interface ExportOptions {
  dxfUnit: 'm' | 'mm' | 'cm' | 'ft' | 'in';
  dxfUncalibrated: 'skip' | 'paper';
  hatch: boolean;
  labels: boolean;
  frames: boolean;
  legend: boolean;
  summaryPage: boolean;
  onlyMarkedPages: boolean;
}

/** `docs` / `groups` are the selected ids, or null for "everything". */
export function buildExportBody(
  format: ExportFormat,
  projectId: string,
  docs: Set<string> | null,
  groups: Set<string> | null,
  o: ExportOptions,
): ExportScopeBody & Record<string, unknown> {
  const scope: ExportScopeBody = {
    project_id: projectId,
    document_ids: docs ? [...docs] : null,
    groups: groups ? [...groups] : null,
  };
  if (format === 'dxf') {
    return { ...scope, unit: o.dxfUnit, uncalibrated: o.dxfUncalibrated, hatch: o.hatch, labels: o.labels, sheet_frames: o.frames };
  }
  if (format === 'pdf') {
    return { ...scope, labels: o.labels, legend: o.legend, summary_page: o.summaryPage, only_marked_pages: o.onlyMarkedPages };
  }
  return scope;
}

export interface Caveat {
  code: 'no_geometry' | 'uncalibrated' | 'no_source_pdf';
  count: number;
}

/** What the chosen format cannot carry, from the preflight numbers. The workbook carries everything. */
export function formatCaveats(format: ExportFormat, pre: Preflight, _scoped: boolean): Caveat[] {
  if (format === 'xlsx') return [];
  const out: Caveat[] = [];
  const noGeometry = pre.total - pre.drawable;
  if (noGeometry > 0) out.push({ code: 'no_geometry', count: noGeometry });
  if (pre.uncalibrated > 0) out.push({ code: 'uncalibrated', count: pre.uncalibrated });
  if (format === 'pdf') {
    const missing = pre.documents.filter((d) => !d.pdf && d.rows > 0).length;
    if (missing > 0) out.push({ code: 'no_source_pdf', count: missing });
  }
  return out;
}
