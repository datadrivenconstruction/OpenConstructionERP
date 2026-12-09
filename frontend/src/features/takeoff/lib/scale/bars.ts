// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Graphic scale bar signal: a row of evenly spaced numeric labels (0 5 10 20 m)
 * whose spacing on paper is the length they name. Unlike a printed ratio this
 * survives a reduced reprint, so it is the strongest signal when present.
 */
import type { VectorSheet } from '../vector/sheet';
import type { TextLine } from './text';

export interface ScaleBar {
  /** Viewer units per label unit. */
  unitsPerUnit: number;
  unit: string;
  unitMm: number;
  ratio: number;
  /** Ticks matched under every label. */
  ticks: boolean;
  from: number;
  to: number;
  bbox: [number, number, number, number];
}

const UNITS: Record<string, { mm: number; name: string }> = {
  m: { mm: 1000, name: 'm' }, mm: { mm: 1, name: 'mm' }, cm: { mm: 10, name: 'cm' }, km: { mm: 1e6, name: 'km' },
  ft: { mm: 304.8, name: 'ft' }, feet: { mm: 304.8, name: 'ft' }, foot: { mm: 304.8, name: 'ft' }, "'": { mm: 304.8, name: 'ft' },
  in: { mm: 25.4, name: 'in' }, '"': { mm: 25.4, name: 'in' }, yd: { mm: 914.4, name: 'yd' }, mi: { mm: 1609344, name: 'mi' },
  meters: { mm: 1000, name: 'm' }, metres: { mm: 1000, name: 'm' }, meter: { mm: 1000, name: 'm' }, metre: { mm: 1000, name: 'm' },
};

function parseLabel(s: string): { v: number; unit?: string } | null {
  const m = /^(\d+(?:[.,]\d+)?)\s*(km|mm|cm|m|ft|feet|foot|in|yd|mi|meters?|metres?|'|")?$/i.exec(s.trim());
  if (!m) return null;
  return { v: Number(m[1]!.replace(',', '.')), unit: m[2]?.toLowerCase() };
}

const unitOnly = (s: string): string | undefined => {
  const t = s.trim().toLowerCase();
  return UNITS[t] ? t : undefined;
};

export function detectScaleBars(sheet: VectorSheet | null, lines: readonly TextLine[]): ScaleBar[] {
  const labels = lines
    .filter((l) => Math.abs(Math.sin(l.angle)) < 0.05)
    .map((l) => ({ l, p: parseLabel(l.str) }))
    .filter((x): x is { l: TextLine; p: { v: number; unit?: string } } => x.p !== null)
    .sort((a, b) => a.l.cy - b.l.cy || a.l.cx - b.l.cx);
  const bars: ScaleBar[] = [];
  // Group into rows by baseline.
  const rows: Array<typeof labels> = [];
  for (const it of labels) {
    const row = rows[rows.length - 1];
    if (row && Math.abs(it.l.cy - row[0]!.l.cy) <= Math.max(it.l.h, row[0]!.l.h) * 0.4) row.push(it);
    else rows.push([it]);
  }
  for (const row of rows) {
    if (row.length < 3) continue;
    row.sort((a, b) => a.l.cx - b.l.cx);
    let best: typeof row = [];
    for (let i = 0; i + 2 < row.length; i++) {
      const step = row[i + 1]!.p.v - row[i]!.p.v;
      const space = row[i + 1]!.l.cx - row[i]!.l.cx;
      if (!(step > 0) || !(space > 0)) continue;
      const run = [row[i]!, row[i + 1]!];
      for (let k = i + 2; k < row.length; k++) {
        const prev = run[run.length - 1]!;
        const okV = Math.abs(row[k]!.p.v - prev.p.v - step) <= Math.abs(step) * 0.02 + 1e-9;
        const okS = Math.abs(row[k]!.l.cx - prev.l.cx - space) <= space * 0.08;
        if (!okV || !okS) break;
        run.push(row[k]!);
      }
      if (run.length >= 3 && run.length > best.length) best = run;
    }
    if (best.length < 3) continue;
    const last = best[best.length - 1]!;
    // Unit: on a label, or a unit-only text right after the last label on the same row.
    let unitKey = best.map((b) => b.p.unit).find((u): u is string => !!u);
    if (!unitKey) {
      const after = lines.find(
        (t) => Math.abs(t.cy - last.l.cy) <= last.l.h && t.cx > last.l.cx && t.cx - last.l.cx <= last.l.h * 8 && unitOnly(t.str),
      );
      unitKey = after ? unitOnly(after.str) : undefined;
    }
    if (!unitKey) continue;
    const unit = UNITS[unitKey]!;
    // Prefer tick marks under each label; fall back to label centres.
    const xs: number[] = [];
    let ticks = true;
    const spacing = (last.l.cx - best[0]!.l.cx) / (best.length - 1);
    for (const b of best) {
      let tx: number | null = null;
      if (sheet) {
        const near = sheet.index.query(b.l.cx, b.l.cy, Math.max(b.l.h * 2.2, 2), 120);
        let bestD = spacing * 0.2;
        for (const id of near.ids) {
          const [x1, y1, x2, y2] = sheet.segment(id);
          if (Math.abs(x2 - x1) > 0.15 * Math.abs(y2 - y1) || Math.abs(y2 - y1) > b.l.h * 3.5) continue;
          const d = Math.abs((x1 + x2) / 2 - b.l.cx);
          if (d < bestD) {
            bestD = d;
            tx = (x1 + x2) / 2;
          }
        }
      }
      if (tx === null) {
        ticks = false;
        xs.push(b.l.cx);
      } else xs.push(tx);
    }
    if (!ticks) xs.splice(0, xs.length, ...best.map((b) => b.l.cx));
    const dv = last.p.v - best[0]!.p.v;
    const unitsPerUnit = (xs[xs.length - 1]! - xs[0]!) / dv;
    if (!(unitsPerUnit > 0)) continue;
    const ratio = unit.mm / ((unitsPerUnit * 25.4) / 72);
    if (!(ratio >= 1 && ratio <= 20000)) continue;
    const bb: [number, number, number, number] = [
      Math.min(...best.map((b) => b.l.bbox[0])), Math.min(...best.map((b) => b.l.bbox[1])),
      Math.max(...best.map((b) => b.l.bbox[2])), Math.max(...best.map((b) => b.l.bbox[3])),
    ];
    bars.push({ unitsPerUnit, unit: unit.name, unitMm: unit.mm, ratio, ticks, from: best[0]!.p.v, to: last.p.v, bbox: bb });
  }
  return bars;
}
