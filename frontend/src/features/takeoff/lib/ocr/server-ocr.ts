// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Server-side OCR of one stored sheet page, used when the on-device reader cannot run. */

import { apiPost } from '@/shared/lib/api';
import type { OcrLine, OcrPage } from './types';

export interface ServerOcrWord {
  text: string;
  conf: number;
  /** [x0, y0, x1, y1] in raster pixels. */
  bbox: [number, number, number, number];
  line: number;
}

export interface ServerOcrResponse {
  width: number;
  height: number;
  px_per_unit: number;
  languages: string[];
  words: ServerOcrWord[];
  ms: number;
}

/** Words of one text line (same `line` index) become one `OcrLine`. */
export function serverResponseToPage(r: ServerOcrResponse): OcrPage {
  const byLine = new Map<number, ServerOcrWord[]>();
  for (const w of r.words) byLine.set(w.line, [...(byLine.get(w.line) ?? []), w]);
  const lines: OcrLine[] = [];
  for (const ws of byLine.values()) {
    ws.sort((a, b) => a.bbox[0] - b.bbox[0]);
    let text = '';
    const starts: number[] = [];
    for (const w of ws) {
      if (text) text += ' ';
      starts.push(text.length);
      text += w.text;
    }
    const x0 = Math.min(...ws.map((w) => w.bbox[0]));
    const y0 = Math.min(...ws.map((w) => w.bbox[1]));
    const x1 = Math.max(...ws.map((w) => w.bbox[2]));
    const y1 = Math.max(...ws.map((w) => w.bbox[3]));
    const spans: Array<[number, number]> = new Array(text.length);
    ws.forEach((w, i) => {
      for (let k = 0; k < w.text.length; k++) {
        const f0 = (w.bbox[0] - x0 + ((w.bbox[2] - w.bbox[0]) * k) / w.text.length) / Math.max(1, x1 - x0);
        const f1 = (w.bbox[0] - x0 + ((w.bbox[2] - w.bbox[0]) * (k + 1)) / w.text.length) / Math.max(1, x1 - x0);
        spans[starts[i]! + k] = [f0, f1];
      }
    });
    for (let i = 0; i < spans.length; i++) spans[i] ??= spans[i - 1] ?? [0, 0];
    lines.push({
      text,
      conf: ws.reduce((s, w) => s + w.conf, 0) / ws.length,
      box: { cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, w: x1 - x0, h: y1 - y0, angle: 0 },
      bbox: [x0, y0, x1, y1],
      script: 'server',
      spans,
    });
  }
  lines.sort((a, b) => a.box.cy - b.box.cy || a.box.cx - b.box.cx);
  return { width: r.width, height: r.height, pxPerUnit: r.px_per_unit, lines, engine: 'server', scripts: r.languages, ms: r.ms, skewDeg: null, limits: [] };
}

export async function ocrPageOnServer(documentId: string, page: number, langs: readonly string[], signal?: AbortSignal): Promise<OcrPage> {
  const res = await apiPost<ServerOcrResponse>(`/v1/takeoff/documents/${encodeURIComponent(documentId)}/pages/${page}/ocr/`, { langs: [...langs] }, { signal });
  return serverResponseToPage(res);
}
