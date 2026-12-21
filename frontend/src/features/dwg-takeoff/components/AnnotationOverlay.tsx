// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Renders DWG takeoff annotations on the 2D canvas.
 *
 * Called from the DxfViewer's render loop — receives the canvas context
 * and draws text pins, arrows, rectangles, distances, and areas on top
 * of the DXF entities.
 */

import type { DwgAnnotation } from '../api';
import type { ViewportState } from '../lib/viewport';
import { worldToScreen } from '../lib/viewport';
import { formatMeasurement } from '../lib/measurement';
import { type CalibrationUnit, toMeters } from '../lib/calibration';
import { isAreaUnit, scaleRawMeasurement } from '../lib/takeoff-totals';
import { fmtFixed } from '@/shared/lib/formatters';
import { formatFeetInches } from '@/modules/pdf-takeoff/data/scale-helpers';
import { usePreferencesStore } from '@/stores/usePreferencesStore';

/** Optional two-click calibration override. When present, every linear
 *  ``measurement_value`` is multiplied by ``unitsPerPixel`` and areal
 *  values by its square, then labelled in ``unit``. When null/undefined
 *  the pre-existing ``drawingScale`` path runs unchanged. */
export interface CalibrationOverride {
  unitsPerPixel: number;
  unit: CalibrationUnit;
}

/** Whether a calibrated LINEAR length should be written in feet and inches.
 *
 *  There are two independent ways for the reader to be working imperial and
 *  this path has to honour both. The estimator can say so for this drawing by
 *  entering the calibration reference in feet or inches, and that wins on its
 *  own: it is a statement about the drawing in front of them, which is more
 *  specific than any global default. Otherwise the measurement-system
 *  preference decides, which is what covers a metric calibration being read by
 *  an estimator who works in feet.
 *
 *  Unlike the PDF takeoff module, DWG calibration deliberately keeps the unit
 *  the user chose instead of canonicalising to metres (see `calibration.ts`),
 *  so `cal.unit` is a declaration here and is read as one. */
function wantsFeetInches(unit: CalibrationUnit): boolean {
  if (unit === 'ft' || unit === 'in') return true;
  return usePreferencesStore.getState().measurementSystem === 'imperial';
}

/** Format a measurement using the calibration override. Linear = "m",
 *  areal = "m²". Precision mirrors page-wide convention (2 decimals for
 *  normal magnitudes).
 *
 *  Exported for tests. This is the second of the two formatting paths on this
 *  screen and it deliberately does NOT go through `formatMeasurement`: it
 *  starts from raw pixels and the estimator's own calibration unit rather than
 *  from a metric-canonical quantity. That difference is why the imperial
 *  notation had to be taught to both, and why closing only the shared seam
 *  would have left a calibrated annotation reading "41.01 ft" beside a
 *  preset-scale one reading 12'-6 3/4" on the same drawing. */
export function formatCalibrated(
  rawValue: number,
  isArea: boolean,
  cal: CalibrationOverride,
): string {
  const factor = isArea ? cal.unitsPerPixel * cal.unitsPerPixel : cal.unitsPerPixel;
  const v = rawValue * factor;
  const unit = isArea ? `${cal.unit}\u00B2` : cal.unit;
  if (!isArea && wantsFeetInches(cal.unit)) {
    // Areas are excluded for the same reason as on the preset path: the
    // notation is for dimensions, not for square measure. An empty string means
    // degenerate or under 1/16", and falling through then keeps a decimal
    // reading rather than blanking the annotation's label entirely.
    const feetInches = formatFeetInches(toMeters(v, cal.unit));
    if (feetInches) return feetInches;
  }
  if (v >= 1000) return `${fmtFixed(v / 1000, 2)}k ${unit}`;
  if (v < 0.01) return `${fmtFixed(v, 4)} ${unit}`;
  if (v < 1) return `${fmtFixed(v, 3)} ${unit}`;
  return `${fmtFixed(v, 2)} ${unit}`;
}

/** Pick between calibrated and preset-scale formatting. Kept in one
 *  place so every renderer picks the same path consistently. */
function measurementLabel(
  ann: DwgAnnotation,
  drawingScale: number,
  cal: CalibrationOverride | undefined,
  fallbackUnit: string,
): string | null {
  if (ann.measurement_value == null) return ann.text ?? null;
  const isArea = isAreaUnit(ann.measurement_unit);
  if (cal) {
    return formatCalibrated(ann.measurement_value, isArea, cal);
  }
  // Same scaling the list, the Summary and the exports use (takeoff-totals).
  const scaled = scaleRawMeasurement(
    ann.measurement_value,
    ann.measurement_unit,
    drawingScale,
  );
  return formatMeasurement(scaled, ann.measurement_unit ?? fallbackUnit);
}

/**
 * Compute the effective stroke thickness for a single annotation.
 * Prefer the new fractional ``thickness`` field; fall back to legacy
 * integer ``line_width``; otherwise default to 2 px to match the
 * renderer's historical behaviour. Selection bumps the width by ~50 %
 * so active annotations are distinguishable without obscuring geometry.
 */
function strokeWidth(ann: DwgAnnotation, isSelected: boolean): number {
  const base =
    typeof ann.thickness === 'number' && ann.thickness > 0
      ? ann.thickness
      : typeof ann.line_width === 'number' && ann.line_width > 0
        ? ann.line_width
        : 2;
  return isSelected ? Math.max(base + 1, base * 1.5) : base;
}

/** Render all annotations onto the provided canvas context. */
export function renderAnnotations(
  ctx: CanvasRenderingContext2D,
  annotations: DwgAnnotation[],
  vp: ViewportState,
  selectedId?: string | null,
  drawingScale: number = 1,
  calibration?: CalibrationOverride,
): void {
  // Rank count markers by creation time so the first one placed is "1" and
  // keeps that number as more are added. Numbering by array order would be
  // unstable: the annotations fetch returns newest-first, so every new click
  // would shove itself in as "1" and renumber the entire tally — unusable for
  // counting. Ranking by ``created_at`` gives a stable, intuitive sequence.
  const countRank = new Map<string, number>();
  annotations
    .filter((a) => a.type === 'count')
    .slice()
    .sort((a, b) => (a.created_at < b.created_at ? -1 : a.created_at > b.created_at ? 1 : 0))
    .forEach((a, i) => countRank.set(a.id, i + 1));

  for (const ann of annotations) {
    const isSelected = ann.id === selectedId;
    const color = isSelected ? '#3b82f6' : ann.color;
    const width = strokeWidth(ann, isSelected);

    switch (ann.type) {
      case 'text_pin':
        renderTextPin(ctx, ann, vp, color, isSelected);
        break;
      case 'count':
        renderCount(ctx, ann, vp, color, isSelected, countRank.get(ann.id) ?? 0);
        break;
      case 'arrow':
        renderArrow(ctx, ann, vp, color, isSelected, width);
        break;
      case 'rectangle':
        renderRectangle(ctx, ann, vp, color, isSelected, width, drawingScale, calibration);
        break;
      case 'distance':
      case 'line':
        renderDistance(ctx, ann, vp, color, isSelected, width, drawingScale, calibration);
        break;
      case 'area':
        renderArea(ctx, ann, vp, color, isSelected, width, drawingScale, calibration);
        break;
      case 'circle':
        renderCircle(ctx, ann, vp, color, isSelected, width, drawingScale, calibration);
        break;
      case 'polyline':
        renderPolyline(ctx, ann, vp, color, isSelected, width, drawingScale, calibration);
        break;
    }
  }
}

function renderCircle(
  ctx: CanvasRenderingContext2D,
  ann: DwgAnnotation,
  vp: ViewportState,
  color: string,
  _isSelected: boolean,
  width = 2,
  drawingScale = 1,
  calibration?: CalibrationOverride,
): void {
  if (ann.points.length < 2) return;
  const center = worldToScreen(ann.points[0]!.x, ann.points[0]!.y, vp);
  const edge = worldToScreen(ann.points[1]!.x, ann.points[1]!.y, vp);
  const dx = edge.x - center.x;
  const dy = edge.y - center.y;
  const radius = Math.sqrt(dx * dx + dy * dy);

  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.beginPath();
  ctx.arc(center.x, center.y, radius, 0, Math.PI * 2);
  ctx.stroke();
  ctx.fillStyle = `${color}1f`;
  ctx.fill();

  // Area label at centre when measurement is available.
  const label = measurementLabel(ann, drawingScale, calibration, 'm\u00B2');
  if (label) {
    ctx.font = '600 11px ui-monospace, monospace';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = 'rgba(0,0,0,0.75)';
    const tw = ctx.measureText(label).width + 10;
    const th = 18;
    ctx.fillRect(center.x - tw / 2, center.y - th / 2, tw, th);
    ctx.fillStyle = '#fff';
    ctx.fillText(label, center.x, center.y + 1);
  }
}

function renderPolyline(
  ctx: CanvasRenderingContext2D,
  ann: DwgAnnotation,
  vp: ViewportState,
  color: string,
  _isSelected: boolean,
  width = 2,
  drawingScale = 1,
  calibration?: CalibrationOverride,
): void {
  if (ann.points.length < 2) return;
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.beginPath();
  const first = worldToScreen(ann.points[0]!.x, ann.points[0]!.y, vp);
  ctx.moveTo(first.x, first.y);
  for (let i = 1; i < ann.points.length; i++) {
    const p = worldToScreen(ann.points[i]!.x, ann.points[i]!.y, vp);
    ctx.lineTo(p.x, p.y);
  }
  ctx.stroke();

  // Total length label at the midpoint of the last segment.
  if (ann.measurement_value != null && ann.points.length >= 2) {
    const pA = worldToScreen(
      ann.points[ann.points.length - 2]!.x,
      ann.points[ann.points.length - 2]!.y,
      vp,
    );
    const pB = worldToScreen(
      ann.points[ann.points.length - 1]!.x,
      ann.points[ann.points.length - 1]!.y,
      vp,
    );
    const mx = (pA.x + pB.x) / 2;
    const my = (pA.y + pB.y) / 2;
    const label = measurementLabel(ann, drawingScale, calibration, 'm');
    if (label) {
      ctx.font = '600 11px ui-monospace, monospace';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillStyle = 'rgba(0,0,0,0.75)';
      const tw = ctx.measureText(label).width + 10;
      const th = 18;
      ctx.fillRect(mx - tw / 2, my - 20 - th / 2, tw, th);
      ctx.fillStyle = '#fff';
      ctx.fillText(label, mx, my - 19);
    }
  }
}

function renderTextPin(
  ctx: CanvasRenderingContext2D,
  ann: DwgAnnotation,
  vp: ViewportState,
  color: string,
  isSelected: boolean,
): void {
  if (ann.points.length < 1) return;
  const pt0 = ann.points[0]!;
  const pos = worldToScreen(pt0.x, pt0.y, vp);

  // Read custom font size from metadata (default 14px — bumped so blank
  // pins show a clearly visible marker).
  const customFontSize =
    ann.metadata && typeof ann.metadata.font_size === 'number'
      ? ann.metadata.font_size
      : 14;

  // Use the annotation's own color (which the popup sets), falling back to the
  // selection highlight / default color passed in.
  const pinColor = isSelected ? color : ann.color || color;

  // Circle marker — min 6px so a blank pin is still obviously visible,
  // and a white halo so dark-coloured pins read against the dark canvas.
  const markerRadius = Math.max(6, customFontSize * 0.5);
  ctx.beginPath();
  ctx.arc(
    pos.x,
    pos.y,
    isSelected ? markerRadius + 3 : markerRadius + 1.5,
    0,
    Math.PI * 2,
  );
  ctx.fillStyle = 'rgba(255, 255, 255, 0.85)';
  ctx.fill();
  ctx.beginPath();
  ctx.arc(pos.x, pos.y, isSelected ? markerRadius + 1 : markerRadius, 0, Math.PI * 2);
  ctx.fillStyle = pinColor;
  ctx.globalAlpha = 0.95;
  ctx.fill();
  ctx.globalAlpha = 1;

  // Label
  if (ann.text) {
    ctx.font = `600 ${customFontSize}px Inter, system-ui, sans-serif`;
    ctx.fillStyle = pinColor;
    ctx.textBaseline = 'bottom';

    // Background pill for readability
    const textMetrics = ctx.measureText(ann.text);
    const pillPad = 4;
    const pillW = textMetrics.width + pillPad * 2;
    const pillH = customFontSize + pillPad;
    const pillX = pos.x + markerRadius + 6;
    const pillY = pos.y - customFontSize - pillPad / 2;

    ctx.fillStyle = 'rgba(0, 0, 0, 0.65)';
    ctx.beginPath();
    const r = 3;
    ctx.moveTo(pillX + r, pillY);
    ctx.lineTo(pillX + pillW - r, pillY);
    ctx.arcTo(pillX + pillW, pillY, pillX + pillW, pillY + r, r);
    ctx.lineTo(pillX + pillW, pillY + pillH - r);
    ctx.arcTo(pillX + pillW, pillY + pillH, pillX + pillW - r, pillY + pillH, r);
    ctx.lineTo(pillX + r, pillY + pillH);
    ctx.arcTo(pillX, pillY + pillH, pillX, pillY + pillH - r, r);
    ctx.lineTo(pillX, pillY + r);
    ctx.arcTo(pillX, pillY, pillX + r, pillY, r);
    ctx.closePath();
    ctx.fill();

    ctx.fillStyle = pinColor;
    ctx.fillText(ann.text, pillX + pillPad, pillY + pillH - pillPad / 2);
  }

  if (isSelected) {
    ctx.strokeStyle = '#3b82f6';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(pos.x, pos.y, markerRadius + 5, 0, Math.PI * 2);
    ctx.stroke();
  }
}

/**
 * Render a count marker: a filled circle in the annotation colour with the
 * sequential count number centred in white. Fixed screen size (like the
 * text-pin marker) so it stays crisp and legible at every zoom level.
 * ``seq`` is the 1-based position of this marker among count annotations.
 */
function renderCount(
  ctx: CanvasRenderingContext2D,
  ann: DwgAnnotation,
  vp: ViewportState,
  color: string,
  isSelected: boolean,
  seq: number,
): void {
  if (ann.points.length < 1) return;
  const pt0 = ann.points[0]!;
  const pos = worldToScreen(pt0.x, pt0.y, vp);

  const markerColor = isSelected ? color : ann.color || color;
  // Fixed radius matched to the text-pin marker's visual weight. Grows a
  // little when more than two digits so 3-digit counts still fit.
  const label = String(seq);
  const baseRadius = 11;
  const radius = label.length > 2 ? baseRadius + (label.length - 2) * 3 : baseRadius;

  // White halo so the marker reads against the dark canvas and any geometry.
  ctx.beginPath();
  ctx.arc(pos.x, pos.y, radius + 1.5, 0, Math.PI * 2);
  ctx.fillStyle = 'rgba(255, 255, 255, 0.9)';
  ctx.fill();

  // Coloured disc.
  ctx.beginPath();
  ctx.arc(pos.x, pos.y, radius, 0, Math.PI * 2);
  ctx.fillStyle = markerColor;
  ctx.fill();

  // Centred white number.
  ctx.font = '700 12px Inter, system-ui, sans-serif';
  ctx.fillStyle = '#fff';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(label, pos.x, pos.y + 0.5);
  ctx.textAlign = 'start';
  ctx.textBaseline = 'alphabetic';

  // Selection ring.
  if (isSelected) {
    ctx.strokeStyle = '#3b82f6';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(pos.x, pos.y, radius + 4, 0, Math.PI * 2);
    ctx.stroke();
  }
}

function renderArrow(
  ctx: CanvasRenderingContext2D,
  ann: DwgAnnotation,
  vp: ViewportState,
  color: string,
  _isSelected: boolean,
  width = 2,
): void {
  if (ann.points.length < 2) return;
  const aPt0 = ann.points[0]!;
  const aPt1 = ann.points[1]!;
  const from = worldToScreen(aPt0.x, aPt0.y, vp);
  const to = worldToScreen(aPt1.x, aPt1.y, vp);

  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.beginPath();
  ctx.moveTo(from.x, from.y);
  ctx.lineTo(to.x, to.y);
  ctx.stroke();

  // Arrowhead
  const angle = Math.atan2(to.y - from.y, to.x - from.x);
  const headLen = 12;
  ctx.fillStyle = color;
  ctx.beginPath();
  ctx.moveTo(to.x, to.y);
  ctx.lineTo(to.x - headLen * Math.cos(angle - 0.4), to.y - headLen * Math.sin(angle - 0.4));
  ctx.lineTo(to.x - headLen * Math.cos(angle + 0.4), to.y - headLen * Math.sin(angle + 0.4));
  ctx.closePath();
  ctx.fill();
}

function renderRectangle(
  ctx: CanvasRenderingContext2D,
  ann: DwgAnnotation,
  vp: ViewportState,
  color: string,
  isSelected: boolean,
  width = 1.5,
  drawingScale = 1,
  calibration?: CalibrationOverride,
): void {
  if (ann.points.length < 2) return;
  const rPt0 = ann.points[0]!;
  const rPt1 = ann.points[1]!;
  const p1 = worldToScreen(rPt0.x, rPt0.y, vp);
  const p2 = worldToScreen(rPt1.x, rPt1.y, vp);

  const x = Math.min(p1.x, p2.x);
  const y = Math.min(p1.y, p2.y);
  const w = Math.abs(p2.x - p1.x);
  const h = Math.abs(p2.y - p1.y);

  ctx.fillStyle = color;
  ctx.globalAlpha = 0.12;
  ctx.fillRect(x, y, w, h);
  ctx.globalAlpha = 1;

  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.strokeRect(x, y, w, h);

  const label = measurementLabel(ann, drawingScale, calibration, 'm\u00B2');
  if (label && ann.measurement_value != null) {
    ctx.font = '600 11px ui-monospace, monospace';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = 'rgba(0,0,0,0.75)';
    const tw = ctx.measureText(label).width + 10;
    const th = 18;
    ctx.fillRect(x + w / 2 - tw / 2, y + h / 2 - th / 2, tw, th);
    ctx.fillStyle = '#fff';
    ctx.fillText(label, x + w / 2, y + h / 2 + 1);
  }

  // Drag handles when selected
  if (isSelected) {
    for (const p of [p1, p2]) {
      ctx.fillStyle = '#3b82f6';
      ctx.fillRect(p.x - 4, p.y - 4, 8, 8);
    }
  }
}

function renderDistance(
  ctx: CanvasRenderingContext2D,
  ann: DwgAnnotation,
  vp: ViewportState,
  color: string,
  _isSelected: boolean,
  width = 1.5,
  drawingScale = 1,
  calibration?: CalibrationOverride,
): void {
  if (ann.points.length < 2) return;
  const dPt0 = ann.points[0]!;
  const dPt1 = ann.points[1]!;
  const p1 = worldToScreen(dPt0.x, dPt0.y, vp);
  const p2 = worldToScreen(dPt1.x, dPt1.y, vp);

  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  // Dashed only for the measurement 'distance' tool so user-drawn 'line'
  // primitives stroke solid (more natural for markup).
  if (ann.type === 'distance') {
    ctx.setLineDash([6, 4]);
  }
  ctx.beginPath();
  ctx.moveTo(p1.x, p1.y);
  ctx.lineTo(p2.x, p2.y);
  ctx.stroke();
  ctx.setLineDash([]);

  // Dimension text
  const label = measurementLabel(ann, drawingScale, calibration, 'm') ?? '';
  if (label) {
    const mx = (p1.x + p2.x) / 2;
    const my = (p1.y + p2.y) / 2;
    ctx.font = 'bold 11px Inter, system-ui, sans-serif';
    ctx.fillStyle = color;
    ctx.textBaseline = 'bottom';
    ctx.textAlign = 'center';
    ctx.fillText(label, mx, my - 4);
    ctx.textAlign = 'start';
  }

  // End markers
  for (const p of [p1, p2]) {
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(p.x, p.y, 3, 0, Math.PI * 2);
    ctx.fill();
  }
}

function renderArea(
  ctx: CanvasRenderingContext2D,
  ann: DwgAnnotation,
  vp: ViewportState,
  color: string,
  _isSelected: boolean,
  width = 1.5,
  drawingScale = 1,
  calibration?: CalibrationOverride,
): void {
  if (ann.points.length < 3) return;
  const screenPts = ann.points.map((p) => worldToScreen(p.x, p.y, vp));
  const first = screenPts[0]!;

  // Fill
  ctx.fillStyle = color;
  ctx.globalAlpha = 0.15;
  ctx.beginPath();
  ctx.moveTo(first.x, first.y);
  for (let i = 1; i < screenPts.length; i++) {
    ctx.lineTo(screenPts[i]!.x, screenPts[i]!.y);
  }
  ctx.closePath();
  ctx.fill();
  ctx.globalAlpha = 1;

  // Outline
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.beginPath();
  ctx.moveTo(first.x, first.y);
  for (let i = 1; i < screenPts.length; i++) {
    ctx.lineTo(screenPts[i]!.x, screenPts[i]!.y);
  }
  ctx.closePath();
  ctx.stroke();

  // Area text at centroid
  const cx = screenPts.reduce((s, p) => s + p.x, 0) / screenPts.length;
  const cy = screenPts.reduce((s, p) => s + p.y, 0) / screenPts.length;
  const label = measurementLabel(ann, drawingScale, calibration, 'm\u00B2') ?? '';
  if (label) {
    ctx.font = 'bold 11px Inter, system-ui, sans-serif';
    ctx.fillStyle = color;
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'center';
    ctx.fillText(label, cx, cy);
    ctx.textAlign = 'start';
  }
}
