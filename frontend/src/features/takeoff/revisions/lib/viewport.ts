/** Pan/zoom maths shared by the revision panes. `screen = page * zoom + pan`. */

export interface View {
  zoom: number;
  panX: number;
  panY: number;
}

export interface Size {
  w: number;
  h: number;
}

export const MIN_ZOOM = 0.02;
export const MAX_ZOOM = 64;

export const clampZoom = (z: number): number =>
  Number.isFinite(z) ? Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, z)) : 1;

/** The view that shows the whole page centred in the box with `pad` px around it. */
export function fitView(page: Size, box: Size, pad = 24): View {
  if (page.w <= 0 || page.h <= 0 || box.w <= 0 || box.h <= 0) return { zoom: 1, panX: 0, panY: 0 };
  const zoom = clampZoom(Math.min((box.w - 2 * pad) / page.w, (box.h - 2 * pad) / page.h));
  return { zoom, panX: (box.w - page.w * zoom) / 2, panY: (box.h - page.h * zoom) / 2 };
}

/** Zoom by `factor` keeping the page point under screen point (cx, cy) fixed. */
export function zoomAt(v: View, factor: number, cx: number, cy: number): View {
  const zoom = clampZoom(v.zoom * factor);
  const k = zoom / v.zoom;
  return { zoom, panX: cx - (cx - v.panX) * k, panY: cy - (cy - v.panY) * k };
}

export const panBy = (v: View, dx: number, dy: number): View => ({ ...v, panX: v.panX + dx, panY: v.panY + dy });

/** Keep at least `keep` px of the page inside the box so it can never be lost off-screen. */
export function clampPan(v: View, page: Size, box: Size, keep = 80): View {
  const w = page.w * v.zoom;
  const h = page.h * v.zoom;
  const minX = keep - w;
  const maxX = box.w - keep;
  const minY = keep - h;
  const maxY = box.h - keep;
  return {
    zoom: v.zoom,
    panX: Math.min(maxX, Math.max(minX, v.panX)),
    panY: Math.min(maxY, Math.max(minY, v.panY)),
  };
}

/** Screen box `[x0, y0, x1, y1]` of a page region, for centring on a change. */
export function viewForRegion(region: number[], box: Size, pad = 96, maxZoom = 8): View {
  const [x0 = 0, y0 = 0, x1 = 0, y1 = 0] = region;
  const w = Math.max(x1 - x0, 1);
  const h = Math.max(y1 - y0, 1);
  const zoom = clampZoom(Math.min(maxZoom, (box.w - 2 * pad) / w, (box.h - 2 * pad) / h));
  return { zoom, panX: box.w / 2 - ((x0 + x1) / 2) * zoom, panY: box.h / 2 - ((y0 + y1) / 2) * zoom };
}
