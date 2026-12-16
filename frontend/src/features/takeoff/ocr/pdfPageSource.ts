// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * A `RasterSource` over a pdf.js page: regions are rendered on demand at the requested size, so a large
 * sheet is read tile by tile and never exists as one bitmap (browsers cap canvases far below an A0 at
 * 300 dpi).
 */

import type { PDFPageProxy } from 'pdfjs-dist';
import type { RasterSource } from '../lib/ocr/types';

/** Raster resolution of a read. 200 dpi keeps 2.5 mm text taller than 19 px. */
export const OCR_DPI = 200;

type Canvas2D = CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D;

function makeCanvas(w: number, h: number): { ctx: Canvas2D; el: HTMLCanvasElement | OffscreenCanvas } {
  if (typeof OffscreenCanvas !== 'undefined') {
    const el = new OffscreenCanvas(w, h);
    return { el, ctx: el.getContext('2d', { willReadFrequently: true }) as OffscreenCanvasRenderingContext2D };
  }
  const el = document.createElement('canvas');
  el.width = w;
  el.height = h;
  return { el, ctx: el.getContext('2d', { willReadFrequently: true }) as CanvasRenderingContext2D };
}

export function pdfPageSource(page: PDFPageProxy, dpi: number = OCR_DPI): { source: RasterSource; pxPerUnit: number } {
  const base = dpi / 72;
  const vp = page.getViewport({ scale: base });
  const width = Math.max(1, Math.ceil(vp.width));
  const height = Math.max(1, Math.ceil(vp.height));
  // pdf.js allows one render per page at a time
  let chain: Promise<unknown> = Promise.resolve();

  const source: RasterSource = {
    width,
    height,
    read(x, y, w, _h, outW, outH, mode) {
      const run = chain.then(async () => {
        const { ctx, el } = makeCanvas(outW, outH);
        ctx.fillStyle = '#fff';
        ctx.fillRect(0, 0, outW, outH);
        const k = outW / w;
        const viewport = page.getViewport({ scale: base * k });
        await page.render({
          canvasContext: ctx as CanvasRenderingContext2D,
          canvas: el as HTMLCanvasElement,
          viewport,
          transform: [1, 0, 0, 1, -x * k * base, -y * k * base],
          background: '#ffffff',
        }).promise;
        const px = ctx.getImageData(0, 0, outW, outH).data;
        const n = outW * outH;
        if (mode === 'gray') {
          const g = new Uint8Array(n);
          for (let i = 0, j = 0; i < n; i++, j += 4) g[i] = (px[j]! * 77 + px[j + 1]! * 150 + px[j + 2]! * 29) >> 8;
          return g;
        }
        const rgb = new Uint8Array(n * 3);
        for (let i = 0, j = 0, o = 0; i < n; i++, j += 4, o += 3) {
          rgb[o] = px[j]!;
          rgb[o + 1] = px[j + 1]!;
          rgb[o + 2] = px[j + 2]!;
        }
        return rgb;
      });
      chain = run.catch(() => undefined);
      return run;
    },
  };
  return { source, pxPerUnit: base };
}
