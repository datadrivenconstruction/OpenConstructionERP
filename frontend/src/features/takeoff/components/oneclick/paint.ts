// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Canvas painting for the one-click preview. Pure drawing, no React. */

import type { ClosedGap, Pt, RoomProposal, WallProposal } from '../../lib/oneclick/types';

export interface Palette {
  accent: string;
  warn: string;
  danger: string;
  ok: string;
}

export function readPalette(el: Element): Palette {
  const cs = getComputedStyle(el);
  const v = (n: string, d: string) => cs.getPropertyValue(n).trim() || d;
  return {
    accent: v('--oe-blue', '#0071e3'),
    warn: v('--oe-warning', '#b45309'),
    danger: v('--oe-error', '#c41e10'),
    ok: v('--oe-success', '#1d7a3a'),
  };
}

function trace(ctx: CanvasRenderingContext2D, ring: readonly Pt[], z: number): void {
  ring.forEach((p, i) => (i ? ctx.lineTo(p.x * z, p.y * z) : ctx.moveTo(p.x * z, p.y * z)));
  ctx.closePath();
}

export interface RoomPaint {
  room: RoomProposal;
  /** 0..1 reveal of the fill. */
  t: number;
  /** Committed rooms keep a calmer look. */
  strong: boolean;
}

export function paintRoom(ctx: CanvasRenderingContext2D, p: RoomPaint, zoom: number, dpr: number, pal: Palette): void {
  const { room, t } = p;
  ctx.save();
  ctx.beginPath();
  trace(ctx, room.outer, zoom);
  for (const h of room.holes) trace(ctx, h, zoom);
  ctx.globalAlpha = (p.strong ? 0.26 : 0.2) * t;
  ctx.fillStyle = pal.accent;
  ctx.fill('evenodd');
  ctx.globalAlpha = 1;
  ctx.lineJoin = 'round';
  ctx.lineWidth = 1.75 * dpr;
  ctx.strokeStyle = pal.accent;
  ctx.stroke();
  // Holes read as cut-outs: dashed inner edge.
  ctx.setLineDash([4 * dpr, 3 * dpr]);
  ctx.lineWidth = 1.25 * dpr;
  for (const h of room.holes) {
    ctx.beginPath();
    trace(ctx, h, zoom);
    ctx.stroke();
  }
  ctx.restore();
  paintGaps(ctx, room.gaps, zoom, dpr, pal);
}

/** Inferred edges: dashed amber with end caps, so an estimator sees what was assumed. */
export function paintGaps(ctx: CanvasRenderingContext2D, gaps: readonly ClosedGap[], zoom: number, dpr: number, pal: Palette): void {
  ctx.save();
  ctx.lineCap = 'round';
  ctx.strokeStyle = pal.warn;
  ctx.fillStyle = pal.warn;
  ctx.lineWidth = 2.25 * dpr;
  ctx.setLineDash([5 * dpr, 4 * dpr]);
  for (const g of gaps) {
    ctx.beginPath();
    ctx.moveTo(g.x1 * zoom, g.y1 * zoom);
    ctx.lineTo(g.x2 * zoom, g.y2 * zoom);
    ctx.stroke();
  }
  ctx.setLineDash([]);
  for (const g of gaps) {
    for (const [x, y] of [[g.x1, g.y1], [g.x2, g.y2]] as const) {
      ctx.beginPath();
      ctx.arc(x * zoom, y * zoom, 2.5 * dpr, 0, Math.PI * 2);
      ctx.fill();
    }
  }
  ctx.restore();
}

/** Open ends that stop a region from closing, pulsing rings. */
export function paintOpenEnds(ctx: CanvasRenderingContext2D, ends: readonly Pt[], zoom: number, dpr: number, pal: Palette, phase: number): void {
  ctx.save();
  ctx.strokeStyle = pal.danger;
  ctx.lineWidth = 2 * dpr;
  ends.slice(0, 6).forEach((e, i) => {
    const r = (6 + 5 * phase) * dpr;
    ctx.globalAlpha = i === 0 ? 1 : 0.55;
    ctx.beginPath();
    ctx.arc(e.x * zoom, e.y * zoom, r, 0, Math.PI * 2);
    ctx.stroke();
  });
  ctx.restore();
}

export function paintWall(ctx: CanvasRenderingContext2D, w: WallProposal, zoom: number, dpr: number, pal: Palette): void {
  ctx.save();
  ctx.lineCap = 'butt';
  ctx.globalAlpha = 0.28;
  ctx.strokeStyle = pal.accent;
  ctx.lineWidth = Math.max(2 * dpr, w.thickness * zoom);
  ctx.beginPath();
  ctx.moveTo(w.x1 * zoom, w.y1 * zoom);
  ctx.lineTo(w.x2 * zoom, w.y2 * zoom);
  ctx.stroke();
  ctx.globalAlpha = 1;
  ctx.lineWidth = 1.5 * dpr;
  ctx.setLineDash([6 * dpr, 4 * dpr]);
  ctx.stroke();
  ctx.restore();
}

export function easeOutCubic(t: number): number {
  const u = 1 - Math.min(1, Math.max(0, t));
  return 1 - u * u * u;
}
