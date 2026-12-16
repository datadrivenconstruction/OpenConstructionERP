// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Quantities written on the drawing ("DRIVEWAY 375 SF"): pure helpers for the
 * panel that lists them. The server reads the notes
 * (`GET /v1/takeoff/documents/{id}/quantity-notes/`); this file pairs each note
 * with a shape drawn near it and turns a confirmed note into a measurement or a
 * BOQ position draft. The pairing reuses the "compare to annotation" rule.
 */
import { compareToAnnotation, type AnnotationComparison } from './annotation-compare';

export type QuantityNoteKind = 'area' | 'length' | 'volume' | 'count';

export interface QuantityNote {
  page: number;
  description: string;
  quantity: number;
  /** Platform unit code: m2, ft2, yd2, m, ft, m3, yd3, pcs. */
  unit: string;
  kind: QuantityNoteKind;
  /** Quantity in m, m2, m3 or pieces. */
  si_value: number;
  /** The figure as printed ("375 SF"). */
  text: string;
  /** [x0, y0, x1, y1] in displayed page points, top-left origin. */
  bbox: [number, number, number, number];
  confidence: number;
}

export interface QuantityNotesPage {
  page: number;
  width: number;
  height: number;
  notes: QuantityNote[];
}

export interface QuantityNotesResponse {
  document_id: string;
  pages: QuantityNotesPage[];
}

/** The fields of a measurement the pairing needs. */
export interface DrawnShape {
  id: string;
  type: string;
  page: number;
  value: number;
  unit: string;
  points: ReadonlyArray<{ x: number; y: number }>;
  quantitySource?: string;
}

export interface DrawnMatch {
  measurementId: string;
  /** The drawn value expressed in the note's own unit, for side-by-side display. */
  drawnInNoteUnit: number;
  comparison: AnnotationComparison;
}

const KIND_TYPES: Record<QuantityNoteKind, readonly string[]> = {
  area: ['area'],
  length: ['distance', 'polyline'],
  volume: ['volume'],
  count: ['count'],
};

const METRIC_UNIT: Record<QuantityNoteKind, string> = {
  area: 'm²',
  length: 'm',
  volume: 'm³',
  count: 'pcs',
};

/** Stable key of a note (page + position + text), for selection state. */
export function noteKey(n: QuantityNote): string {
  return `${n.page}:${n.bbox.map((v) => Math.round(v)).join(',')}:${n.text}`;
}

/**
 * The drawn measurement nearest to a note: same page, same kind, stored in the
 * metric unit, and its bounding box grown by the margin `nearestAnnotation` uses
 * contains the note's centre. Notes turned into measurements are ignored.
 */
export function nearestDrawn(note: QuantityNote, shapes: readonly DrawnShape[]): DrawnMatch | null {
  const cx = (note.bbox[0] + note.bbox[2]) / 2;
  const cy = (note.bbox[1] + note.bbox[3]) / 2;
  const types = KIND_TYPES[note.kind];
  let best: { s: DrawnShape; d: number } | null = null;
  for (const s of shapes) {
    if (s.page !== note.page || s.quantitySource === 'annotation' || !types.includes(s.type)) continue;
    if (s.unit !== METRIC_UNIT[note.kind] || !(s.value > 0) || s.points.length < 2) continue;
    const xs = s.points.map((p) => p.x);
    const ys = s.points.map((p) => p.y);
    const minX = Math.min(...xs);
    const maxX = Math.max(...xs);
    const minY = Math.min(...ys);
    const maxY = Math.max(...ys);
    const margin = Math.max(36, 0.15 * Math.max(maxX - minX, maxY - minY));
    if (cx < minX - margin || cx > maxX + margin || cy < minY - margin || cy > maxY + margin) continue;
    const d = Math.hypot(cx - (minX + maxX) / 2, cy - (minY + maxY) / 2);
    if (!best || d < best.d) best = { s, d };
  }
  if (!best) return null;
  const comparison = compareToAnnotation(best.s.value, note.si_value);
  if (!comparison) return null;
  const perUnit = note.quantity > 0 ? note.si_value / note.quantity : 1;
  return { measurementId: best.s.id, drawnInNoteUnit: best.s.value / perUnit, comparison };
}

export interface NoteMeasurementDraft {
  type: 'area' | 'distance' | 'volume' | 'count';
  value: number;
  unit: string;
  /** One anchor point at the note's centre: the value comes from the text, not from geometry. */
  points: Array<{ x: number; y: number }>;
}

/** A measurement built from a confirmed note, in the metric unit takeoff stores. */
export function noteToMeasurement(note: QuantityNote): NoteMeasurementDraft {
  const type = note.kind === 'length' ? 'distance' : note.kind;
  return {
    type,
    value: note.kind === 'count' ? Math.round(note.si_value) : note.si_value,
    unit: METRIC_UNIT[note.kind],
    points: [{ x: (note.bbox[0] + note.bbox[2]) / 2, y: (note.bbox[1] + note.bbox[3]) / 2 }],
  };
}

/** Next free `DN.###` ordinal ("drawing note") after the ones a BOQ already holds. */
export function nextNoteOrdinal(existing: ReadonlyArray<string | null | undefined>, offset = 0): string {
  let max = 0;
  for (const o of existing) {
    const m = /^DN\.(\d+)$/.exec(o ?? '');
    if (m) max = Math.max(max, parseInt(m[1]!, 10));
  }
  return `DN.${String(max + 1 + offset).padStart(3, '0')}`;
}

/** Provenance stored on a BOQ position created from a note. */
export function notePositionMetadata(note: QuantityNote, documentId: string): Record<string, unknown> {
  return {
    takeoff_source: 'annotation',
    takeoff_document_id: documentId,
    takeoff_page: note.page,
    annotation_text: note.text,
    annotation_bbox: note.bbox,
  };
}
