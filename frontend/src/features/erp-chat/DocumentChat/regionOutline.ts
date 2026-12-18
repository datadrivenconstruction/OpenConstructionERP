// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import type { TFunction } from 'i18next';
import type { ChatRegion } from './types';
import type { Point2 } from './useChatRegionStore';

/**
 * The outline of the active region in document coordinates, or null when it
 * belongs to another document or, with `page` given, to another page.
 */
export function regionOutlineOn(
  region: ChatRegion | null,
  on: { kind: 'pdf' | 'dwg'; docId: string | null | undefined; page?: number },
): Point2[] | null {
  if (!region || region.kind !== on.kind || !on.docId || region.doc_id !== on.docId) return null;
  if (on.page !== undefined && region.page !== on.page) return null;
  if (region.polygon && region.polygon.length >= 3) return region.polygon;
  const [x0, y0, x1, y1] = region.bbox;
  return [
    { x: x0, y: y0 },
    { x: x1, y: y0 },
    { x: x1, y: y1 },
    { x: x0, y: y1 },
  ];
}

/** Dashed accent outline with a light fill; the viewer passes its own point-to-screen mapping. */
export function drawRegionOutline(
  ctx: CanvasRenderingContext2D,
  outline: readonly Point2[] | null | undefined,
  opts: { toScreen: (p: Point2) => Point2; dpr: number },
): void {
  if (!outline || outline.length < 3) return;
  const accent = getComputedStyle(document.documentElement).getPropertyValue('--oe-blue').trim() || '#0071e3';
  ctx.save();
  ctx.strokeStyle = accent;
  ctx.fillStyle = accent;
  ctx.lineWidth = 2 * opts.dpr;
  ctx.setLineDash([6 * opts.dpr, 4 * opts.dpr]);
  ctx.beginPath();
  outline.forEach((point, i) => {
    const p = opts.toScreen(point);
    if (i === 0) ctx.moveTo(p.x, p.y);
    else ctx.lineTo(p.x, p.y);
  });
  ctx.closePath();
  ctx.globalAlpha = 0.08;
  ctx.fill();
  ctx.globalAlpha = 1;
  ctx.stroke();
  ctx.restore();
}

/**
 * Label of the area stored with a question. The server keeps where the area
 * was, not the chip's text, so counts and sizes of the drawing are not in it.
 */
export function storedRegionLabel(
  row: { renderer?: string | null; renderer_data?: unknown },
  t: TFunction,
): string | undefined {
  if (row.renderer !== 'chat_region') return undefined;
  const region = (row.renderer_data as { region?: Partial<ChatRegion> & { element_count?: number } } | null)?.region;
  if (!region || typeof region !== 'object') return undefined;
  if (region.kind === 'pdf') {
    return t('chat.region.chip_page', { defaultValue: 'Page {{page}}', page: region.page ?? 1 });
  }
  if (region.kind === 'bim' && typeof region.element_count === 'number') {
    return t('chat.region.chip_elements', { defaultValue: 'Elements: {{count}}', count: region.element_count });
  }
  if (region.kind === 'screen' && Array.isArray(region.bbox)) {
    const [x0, y0, x1, y1] = region.bbox;
    return t('chat.region.chip_screen', {
      defaultValue: 'Screen area · {{w}}×{{h}}',
      w: Math.round(x1 - x0),
      h: Math.round(y1 - y0),
    });
  }
  return t('dwg_takeoff.area', { defaultValue: 'Area' });
}
