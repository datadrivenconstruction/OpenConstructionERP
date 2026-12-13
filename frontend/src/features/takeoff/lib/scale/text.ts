// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Positioned text from the PDF text layer, in viewer units (same space as the
 * vector sheet). CAD exports often emit one item per glyph or per word, so
 * items are merged into lines before anything reads them.
 */

export interface TextRun {
  str: string;
  /** Baseline start, viewer units. */
  x: number;
  y: number;
  /** Advance width along the baseline. */
  w: number;
  /** Glyph height (font size). */
  h: number;
  /** Baseline direction in radians (0 = left to right, y down). */
  angle: number;
}

export interface TextLine extends TextRun {
  /** Axis-aligned box [minX, minY, maxX, maxY]. */
  bbox: [number, number, number, number];
  cx: number;
  cy: number;
}

export interface PdfTextItemLike {
  str: string;
  transform: number[];
  width: number;
  height: number;
}

/** pdf.js text items -> runs in viewer units via the viewport transform. */
export function runsFromTextItems(
  items: readonly PdfTextItemLike[],
  vt: readonly [number, number, number, number, number, number],
): TextRun[] {
  const out: TextRun[] = [];
  for (const it of items) {
    if (!it.str || !it.str.trim() || !it.transform || it.transform.length < 6) continue;
    const t = it.transform;
    // user space -> viewer space: vt * t
    const a = vt[0] * t[0]! + vt[2] * t[1]!;
    const b = vt[1] * t[0]! + vt[3] * t[1]!;
    const c = vt[0] * t[2]! + vt[2] * t[3]!;
    const d = vt[1] * t[2]! + vt[3] * t[3]!;
    const x = vt[0] * t[4]! + vt[2] * t[5]! + vt[4];
    const y = vt[1] * t[4]! + vt[3] * t[5]! + vt[5];
    const h = Math.hypot(c, d) || it.height * Math.hypot(vt[2], vt[3]);
    const scale = Math.hypot(a, b);
    const w = it.width * (Math.hypot(vt[0], vt[1]) || 1) || it.str.length * h * 0.5;
    if (!(h > 0) || !Number.isFinite(x + y + w + h)) continue;
    void scale;
    out.push({ str: it.str, x, y, w, h, angle: Math.atan2(b, a) });
  }
  return out;
}

/** Merge runs that sit on one baseline into lines (handles per-glyph exports). */
export function buildLines(runs: readonly TextRun[]): TextLine[] {
  // Work in each run's own reading frame; bucket by angle first.
  const buckets = new Map<number, TextRun[]>();
  for (const r of runs) {
    const key = Math.round((((r.angle % Math.PI) + Math.PI) % Math.PI) / (Math.PI / 36));
    const arr = buckets.get(key);
    if (arr) arr.push(r);
    else buckets.set(key, [r]);
  }
  const lines: TextLine[] = [];
  for (const group of buckets.values()) {
    const ang = group[0]!.angle;
    const ux = Math.cos(ang);
    const uy = Math.sin(ang);
    // along = projection on the reading direction, across = on its normal.
    const prepared = group
      .map((r) => ({ r, along: r.x * ux + r.y * uy, across: -r.x * uy + r.y * ux }))
      .sort((p, q) => p.across - q.across || p.along - q.along);
    let cur: typeof prepared = [];
    const flush = () => {
      if (cur.length === 0) return;
      cur.sort((p, q) => p.along - q.along);
      let str = '';
      let endAlong = cur[0]!.along;
      let h = 0;
      for (const p of cur) {
        const gap = p.along - endAlong;
        if (str && gap > p.r.h * 0.22) str += ' ';
        str += p.r.str;
        endAlong = Math.max(endAlong, p.along + p.r.w);
        h = Math.max(h, p.r.h);
      }
      const first = cur[0]!;
      const total = endAlong - first.along;
      const x = first.r.x;
      const y = first.r.y;
      const ex = x + ux * total;
      const ey = y + uy * total;
      const nx = -uy * h;
      const ny = ux * h;
      const xs = [x, ex, x - nx, ex - nx];
      const ys = [y, ey, y - ny, ey - ny];
      const bbox: [number, number, number, number] = [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
      lines.push({
        str: str.replace(/\s+/g, ' ').trim(), x, y, w: total, h, angle: ang, bbox,
        cx: (bbox[0] + bbox[2]) / 2, cy: (bbox[1] + bbox[3]) / 2,
      });
      cur = [];
    };
    let prevAcross = -Infinity;
    let prevH = 0;
    let prevEnd = -Infinity;
    for (const p of prepared) {
      const sameRow = Math.abs(p.across - prevAcross) <= Math.max(prevH, p.r.h) * 0.35;
      if (cur.length && !(sameRow && p.along - prevEnd <= p.r.h * 2.5)) flush();
      if (cur.length === 0) prevAcross = p.across;
      cur.push(p);
      prevH = p.r.h;
      prevEnd = Math.max(sameRow ? prevEnd : -Infinity, p.along + p.r.w);
    }
    flush();
  }
  return lines.filter((l) => l.str.length > 0);
}

/**
 * Candidate strings to parse for scale notes: each line, and each line joined to
 * the one right below it ("SCALE" over "1:100" is common in captions).
 */
export function noteCandidates(lines: readonly TextLine[]): Array<{ text: string; bbox: [number, number, number, number]; line: TextLine }> {
  const out: Array<{ text: string; bbox: [number, number, number, number]; line: TextLine }> = [];
  for (const l of lines) out.push({ text: l.str, bbox: l.bbox, line: l });
  const sorted = [...lines].sort((p, q) => p.cy - q.cy);
  for (let i = 0; i < sorted.length; i++) {
    const a = sorted[i]!;
    for (let j = i + 1; j < sorted.length; j++) {
      const b = sorted[j]!;
      const dy = b.cy - a.cy;
      if (dy > a.h * 2.2) break;
      if (dy <= 0 || Math.abs(a.angle - b.angle) > 0.05) continue;
      const overlap = Math.min(a.bbox[2], b.bbox[2]) - Math.max(a.bbox[0], b.bbox[0]);
      if (overlap <= 0) continue;
      out.push({
        text: `${a.str} ${b.str}`,
        bbox: [Math.min(a.bbox[0], b.bbox[0]), Math.min(a.bbox[1], b.bbox[1]), Math.max(a.bbox[2], b.bbox[2]), Math.max(a.bbox[3], b.bbox[3])],
        line: a,
      });
    }
  }
  return out;
}
