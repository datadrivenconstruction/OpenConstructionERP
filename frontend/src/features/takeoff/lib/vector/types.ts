// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Public contract of the client-side PDF vector layer.
 *
 * Every coordinate is in PDF "viewer units": the page viewport at scale 1
 * (1 pt = 1/72 in, rotation applied, origin top-left, y down). That is the same
 * space as stored measurement points, so a snapped point can be stored as is.
 *
 * Segments live in flat typed arrays (4 floats per segment: x1,y1,x2,y2) so a
 * sheet with a million segments stays a few tens of MB and can cross a worker
 * boundary by transfer instead of structured clone.
 */

/** Segment flag bits (`VectorSheet.flags[i]`). */
export const SEG_STROKE = 1;
export const SEG_FILL = 2;
/** Piece of a flattened Bezier curve (not a straight edge in the source). */
export const SEG_CURVE = 4;
/** The start / end of the segment is a real path vertex (not a flattening cut). */
export const SEG_START_REAL = 8;
export const SEG_END_REAL = 16;

export interface SegmentIndexData {
  /** x1,y1,x2,y2 per segment. */
  coords: Float32Array;
  count: number;
  originX: number;
  originY: number;
  cellSize: number;
  cols: number;
  rows: number;
  /** CSR: items of cell c are `cellItems[cellStart[c] .. cellStart[c+1])`. */
  cellStart: Uint32Array;
  cellItems: Uint32Array;
  /** Segments too long for the grid; scanned on every query. */
  longs: Uint32Array;
}

export interface VectorSheetData {
  /** Page size in viewer units. */
  width: number;
  height: number;
  coords: Float32Array;
  flags: Uint8Array;
  /** Stroke width in viewer units (0 for pure fills). */
  widths: Float32Array;
  count: number;
  /** True when the segment cap was hit and the tail of the sheet was dropped. */
  truncated: boolean;
}

export type SnapKind =
  | 'endpoint'
  | 'intersection'
  | 'midpoint'
  | 'perpendicular'
  | 'nearest';

export interface SnapHit {
  kind: SnapKind;
  /** Snapped point, viewer units. */
  x: number;
  y: number;
  /** Distance from the raw cursor, viewer units. */
  distance: number;
  /** Source segment ids (one, or two for an intersection). */
  segments: [number] | [number, number];
}

export interface SnapOptions {
  /** Catch radius in viewer units (`screenPx / zoom`). */
  radius: number;
  /** Enabled kinds; omitted = all. */
  kinds?: ReadonlySet<SnapKind>;
  /** Previous placed point; enables `perpendicular`. */
  anchor?: { x: number; y: number } | null;
}
