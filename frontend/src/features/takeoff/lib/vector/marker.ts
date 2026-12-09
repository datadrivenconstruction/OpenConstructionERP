// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Snap marker glyphs for the magnetic cursor. One glyph per snap kind, drawn
 * with a light halo so they read on white paper and on dense hatching, plus a
 * small label chip naming the snap so the cue is never colour-only.
 */
import type { SnapHit, SnapKind } from './types';

export const SNAP_ACCENT = '#059669';

export type SnapLabels = Partial<Record<SnapKind, string>>;

export const DEFAULT_SNAP_LABELS: Record<SnapKind, string> = {
  endpoint: 'Endpoint',
  intersection: 'Intersection',
  midpoint: 'Midpoint',
  perpendicular: 'Perpendicular',
  nearest: 'On line',
};

function glyphPath(ctx: CanvasRenderingContext2D, kind: SnapKind, x: number, y: number, r: number): void {
  ctx.beginPath();
  switch (kind) {
    case 'endpoint':
      ctx.rect(x - r, y - r, 2 * r, 2 * r);
      break;
    case 'midpoint':
      ctx.moveTo(x, y - r);
      ctx.lineTo(x + r, y + r * 0.8);
      ctx.lineTo(x - r, y + r * 0.8);
      ctx.closePath();
      break;
    case 'intersection':
      ctx.moveTo(x - r, y - r);
      ctx.lineTo(x + r, y + r);
      ctx.moveTo(x + r, y - r);
      ctx.lineTo(x - r, y + r);
      break;
    case 'perpendicular':
      ctx.moveTo(x - r, y + r);
      ctx.lineTo(x + r, y + r);
      ctx.moveTo(x - r, y + r);
      ctx.lineTo(x - r, y - r);
      ctx.moveTo(x - r, y);
      ctx.lineTo(x, y);
      ctx.lineTo(x, y + r);
      break;
    case 'nearest':
      ctx.moveTo(x - r, y - r);
      ctx.lineTo(x + r, y - r);
      ctx.lineTo(x - r, y + r);
      ctx.lineTo(x + r, y + r);
      ctx.closePath();
      break;
  }
}

/**
 * @param ctx   overlay context (canvas pixels = css px * dpr)
 * @param hit   snap result in viewer units
 * @param zoom  css px per viewer unit
 */
export function drawSnapMarker(
  ctx: CanvasRenderingContext2D,
  hit: SnapHit,
  zoom: number,
  dpr: number,
  labels: SnapLabels = DEFAULT_SNAP_LABELS,
): void {
  const x = hit.x * zoom * dpr;
  const y = hit.y * zoom * dpr;
  const r = 5.5 * dpr;
  ctx.save();
  ctx.setLineDash([]);
  ctx.globalAlpha = 1;
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  // halo, then accent stroke
  ctx.strokeStyle = 'rgba(255,255,255,0.95)';
  ctx.lineWidth = 4 * dpr;
  glyphPath(ctx, hit.kind, x, y, r);
  ctx.stroke();
  ctx.strokeStyle = SNAP_ACCENT;
  ctx.lineWidth = 1.75 * dpr;
  glyphPath(ctx, hit.kind, x, y, r);
  ctx.stroke();
  // chip
  const text = labels[hit.kind] ?? DEFAULT_SNAP_LABELS[hit.kind];
  ctx.font = `${11 * dpr}px system-ui, -apple-system, "Segoe UI", sans-serif`;
  const padX = 6 * dpr;
  const w = ctx.measureText(text).width + padX * 2;
  const h = 18 * dpr;
  const cx = x + 10 * dpr;
  const cy = y + 10 * dpr;
  ctx.fillStyle = 'rgba(17,24,39,0.9)';
  ctx.beginPath();
  const rad = 5 * dpr;
  ctx.moveTo(cx + rad, cy);
  ctx.arcTo(cx + w, cy, cx + w, cy + h, rad);
  ctx.arcTo(cx + w, cy + h, cx, cy + h, rad);
  ctx.arcTo(cx, cy + h, cx, cy, rad);
  ctx.arcTo(cx, cy, cx + w, cy, rad);
  ctx.closePath();
  ctx.fill();
  ctx.fillStyle = '#fff';
  ctx.textBaseline = 'middle';
  ctx.fillText(text, cx + padX, cy + h / 2 + 0.5 * dpr);
  ctx.restore();
}
