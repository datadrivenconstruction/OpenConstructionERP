// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The API other takeoff features use to read OCR output: words, full text, placed text items (the shape the
 * viewer's search and scale detection already consume) and sub-line search hits with exact boxes.
 */

import { boxCorners } from './geometry';
import type { OcrLine, OcrPage, OcrWord, Pt } from './types';
import type { TextItem, TextMatch } from '../takeoff-textsearch';

/** Case-, width- and accent-insensitive comparison form that keeps string length (one code unit each). */
export function foldForSearch(s: string): string {
  let out = '';
  for (const ch of s) {
    const lower = ch.toLowerCase();
    const base = lower.normalize('NFD').replace(/\p{M}/gu, '');
    out += base.length === ch.length ? base : lower.length === ch.length ? lower : ch;
  }
  return out;
}

/** Quad (4 corners) and envelope of characters `[start, end)` of a line. */
export function lineSlice(line: OcrLine, start: number, end: number): { quad: [Pt, Pt, Pt, Pt]; bbox: [number, number, number, number] } {
  const a = Math.max(0, Math.min(line.spans.length - 1, start));
  const b = Math.max(a, Math.min(line.spans.length - 1, end - 1));
  const u0 = line.spans[a]![0];
  const u1 = line.spans[b]![1];
  const sub = {
    ...line.box,
    w: Math.max(1, (u1 - u0) * line.box.w),
    cx: line.box.cx + ((u0 + u1) / 2 - 0.5) * line.box.w * Math.cos(line.box.angle),
    cy: line.box.cy + ((u0 + u1) / 2 - 0.5) * line.box.w * Math.sin(line.box.angle),
  };
  const quad = boxCorners(sub);
  const xs = quad.map((p) => p.x);
  const ys = quad.map((p) => p.y);
  return { quad, bbox: [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)] };
}

/** Whitespace-separated tokens with their own boxes, in line order. */
export function ocrWords(page: OcrPage): OcrWord[] {
  const out: OcrWord[] = [];
  page.lines.forEach((line, li) => {
    const re = /\S+/gu;
    let m: RegExpExecArray | null;
    while ((m = re.exec(line.text))) {
      out.push({ text: m[0], conf: line.conf, bbox: lineSlice(line, m.index, m.index + m[0].length).bbox, line: li });
    }
  });
  return out;
}

export function ocrText(page: OcrPage): string {
  return page.lines.map((l) => l.text).join('\n');
}

/**
 * Lines as placed text items in top-left PDF-unit space (the shape `takeoff-textsearch` and the scale
 * detector read). `pxPerUnit` defaults to the page's own.
 */
export function ocrPageToTextItems(page: OcrPage, pxPerUnit: number = page.pxPerUnit): TextItem[] {
  const k = pxPerUnit > 0 ? 1 / pxPerUnit : 1;
  return page.lines.map((l) => ({ str: l.text, box: { minX: l.bbox[0] * k, minY: l.bbox[1] * k, maxX: l.bbox[2] * k, maxY: l.bbox[3] * k } }));
}

export interface OcrHit {
  line: number;
  start: number;
  end: number;
  /** Corners of the matched characters, raster pixels. */
  quad: [Pt, Pt, Pt, Pt];
  bbox: [number, number, number, number];
  snippet: string;
}

/** Every occurrence of `query` in the page (folded comparison), with exact sub-line boxes. */
export function findInOcrPage(page: OcrPage, query: string): OcrHit[] {
  const q = foldForSearch(query.trim());
  if (!q) return [];
  const hits: OcrHit[] = [];
  page.lines.forEach((line, li) => {
    const hay = foldForSearch(line.text);
    let at = hay.indexOf(q);
    while (at !== -1) {
      const { quad, bbox } = lineSlice(line, at, at + q.length);
      hits.push({ line: li, start: at, end: at + q.length, quad, bbox, snippet: line.text.length > 64 ? `${line.text.slice(0, 64)}…` : line.text });
      at = hay.indexOf(q, at + q.length);
    }
  });
  return hits;
}

/**
 * Search hits of one page as the viewer's `TextMatch` (box in PDF units, top-left), boxing only the matched
 * characters. `startIndex` seeds the running ordinal like `findMatchesInPage`.
 */
export function ocrMatchesForPage(page: OcrPage, query: string, pageNumber: number, startIndex = 0): TextMatch[] {
  const k = page.pxPerUnit > 0 ? 1 / page.pxPerUnit : 1;
  return findInOcrPage(page, query).map((h, i) => ({
    page: pageNumber,
    index: startIndex + i,
    box: { minX: h.bbox[0] * k, minY: h.bbox[1] * k, maxX: h.bbox[2] * k, maxY: h.bbox[3] * k },
    snippet: h.snippet,
  }));
}
