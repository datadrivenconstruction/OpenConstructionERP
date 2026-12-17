// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { useChatPageContext } from '../chatPageContext';
import { sceneCanvasRenderers } from '@/shared/ui/BIMViewer/sceneCanvasRenderers';
import { RegionSelectOverlay } from './RegionSelectOverlay';
import { bboxOf, useChatRegionStore, type Point2, type RegionMode } from './useChatRegionStore';
import type { ChatRegion } from './types';

const MAX_SIDE = 1024;
const MAX_TEXT = 4000;
const MAX_IMAGE_BYTES = 600_000;

export interface ViewportRect {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

/** Longest side capped at `max`; never enlarges. */
export function scaledSize(w: number, h: number, max = MAX_SIDE): { w: number; h: number } {
  const k = Math.min(1, max / Math.max(w, h, 1));
  return { w: Math.max(1, Math.round(w * k)), h: Math.max(1, Math.round(h * k)) };
}

function isHidden(el: Element): boolean {
  const cs = window.getComputedStyle(el);
  return cs.display === 'none' || cs.visibility === 'hidden' || cs.opacity === '0';
}

/** Every visible canvas that overlaps the rect, drawn into one image of the rect's size. */
export function captureCanvases(rect: ViewportRect): { dataUrl: string; mime: 'image/png' | 'image/jpeg' } | null {
  const w = rect.x1 - rect.x0;
  const h = rect.y1 - rect.y0;
  const size = scaledSize(w, h);
  const out = document.createElement('canvas');
  out.width = size.w;
  out.height = size.h;
  const ctx = out.getContext('2d');
  if (!ctx) return null;
  const k = size.w / w;
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, out.width, out.height);
  let drawn = 0;
  for (const canvas of Array.from(document.querySelectorAll('canvas'))) {
    if (isHidden(canvas) || canvas.closest('[data-chat-region-ignore]')) continue;
    const r = canvas.getBoundingClientRect();
    const ix0 = Math.max(rect.x0, r.left);
    const iy0 = Math.max(rect.y0, r.top);
    const ix1 = Math.min(rect.x1, r.right);
    const iy1 = Math.min(rect.y1, r.bottom);
    if (ix1 <= ix0 || iy1 <= iy0 || !canvas.clientWidth || !canvas.clientHeight) continue;
    sceneCanvasRenderers.get(canvas)?.();
    const sx = canvas.width / canvas.clientWidth;
    const sy = canvas.height / canvas.clientHeight;
    try {
      ctx.drawImage(
        canvas,
        (ix0 - r.left) * sx,
        (iy0 - r.top) * sy,
        (ix1 - ix0) * sx,
        (iy1 - iy0) * sy,
        (ix0 - rect.x0) * k,
        (iy0 - rect.y0) * k,
        (ix1 - ix0) * k,
        (iy1 - iy0) * k,
      );
      drawn += 1;
    } catch {
      // A tainted canvas cannot be read; the text still goes along.
    }
  }
  if (drawn === 0) return null;
  let dataUrl = out.toDataURL('image/png');
  let mime: 'image/png' | 'image/jpeg' = 'image/png';
  // Base64 is 4/3 of the bytes.
  if ((dataUrl.length * 3) / 4 > MAX_IMAGE_BYTES) {
    dataUrl = out.toDataURL('image/jpeg', 0.85);
    mime = 'image/jpeg';
  }
  return { dataUrl, mime };
}

/** Visible text of the page under the rect, the chat dock excluded. */
export function textUnder(rect: ViewportRect, max = MAX_TEXT): string {
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const parts: string[] = [];
  let total = 0;
  const range = document.createRange();
  for (let node = walker.nextNode(); node && total < max; node = walker.nextNode()) {
    const value = (node.nodeValue ?? '').replace(/\s+/g, ' ').trim();
    if (!value) continue;
    const parent = node.parentElement;
    if (!parent || /^(SCRIPT|STYLE|NOSCRIPT)$/.test(parent.tagName)) continue;
    if (parent.closest('[data-testid="floating-chat-panel"], [data-chat-region-ignore]')) continue;
    range.selectNodeContents(node);
    const hit = Array.from(range.getClientRects()).some(
      (r) => r.width > 0 && r.height > 0 && r.right > rect.x0 && r.left < rect.x1 && r.bottom > rect.y0 && r.top < rect.y1,
    );
    if (!hit || isHidden(parent)) continue;
    parts.push(value);
    total += value.length + 1;
  }
  return parts.join(' ').slice(0, max);
}

/** The screen region of a finished gesture: bbox, snapshot of the canvases and the text under it. */
export function buildScreenRegion(points: Point2[]): { region: ChatRegion; width: number; height: number } {
  const [x0, y0, x1, y1] = bboxOf(points);
  const rect = { x0, y0, x1, y1 };
  const shot = captureCanvases(rect);
  const text = textUnder(rect);
  const region: ChatRegion = {
    kind: 'screen',
    space: 'css_px',
    bbox: [x0, y0, x1, y1],
    ...(shot
      ? { snapshot_png: shot.dataUrl.slice(shot.dataUrl.indexOf(',') + 1), snapshot_mime: shot.mime }
      : {}),
    ...(text ? { text } : {}),
  };
  return { region, width: Math.round(x1 - x0), height: Math.round(y1 - y0) };
}

/** Full-window selection for pages that have no area selection of their own. */
export function ScreenRegionOverlay({ mode }: { mode: RegionMode }) {
  const { t } = useTranslation();
  return createPortal(
    <RegionSelectOverlay
      fixed
      mode={mode}
      onCancel={() => useChatRegionStore.getState().cancel()}
      onDone={(points) => {
        const { region, width, height } = buildScreenRegion(points);
        useChatRegionStore
          .getState()
          .setRegion(region, t('chat.region.chip_screen', { defaultValue: 'Screen area · {{w}}×{{h}}', w: width, h: height }));
      }}
    />,
    document.body,
  );
}

/** Mounted once by the dock: shows the screen selection while armed on a page that draws none itself. */
export function ScreenRegionHost() {
  const armed = useChatRegionStore((s) => s.armed);
  const hosted = Boolean(useChatPageContext()?.regionHost);
  if (!armed || hosted) return null;
  return <ScreenRegionOverlay mode={armed} />;
}
