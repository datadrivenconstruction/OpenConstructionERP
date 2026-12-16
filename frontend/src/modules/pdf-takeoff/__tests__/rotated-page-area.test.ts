// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Area on rotated sheets (/Rotate 90, 180, 270). The viewer renders with
 * page.getViewport({ scale: zoom }) whose rotation defaults to the page's own
 * /Rotate, and stores points divided by zoom, so stored points live in the
 * rotated scale-1 viewport (1 unit = 1 pt). Rotation is an isometry of that
 * space, so the area must not depend on it. This drives real pdf.js pages
 * carrying /Rotate so a change to how rotation is applied would fail here.
 */
import { describe, expect, it } from 'vitest';
import { getDocument } from 'pdfjs-dist/legacy/build/pdf.mjs';
import { polygonAreaPixels, presetScale, toRealArea } from '../data/scale-helpers';
import { fromApiFormat, pageScalesFromServer } from '../useMeasurementPersistence';
import type { MeasurementResponse } from '@/features/takeoff/api';

const SQ_FT = 0.3048 * 0.3048;
const ARCH_QUARTER = 48; // 1/4" = 1'-0"
const ARCH_EIGHTH = 96; // 1/8" = 1'-0"

/** A one-page 36 x 24 in sheet carrying the given /Rotate. */
function sheetPdf(rotation: number): Uint8Array {
  const objs = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 2592 1728] /Rotate ${rotation} >>`,
  ];
  let s = '%PDF-1.4\n';
  const offsets: number[] = [];
  objs.forEach((o, i) => {
    offsets.push(s.length);
    s += `${i + 1} 0 obj\n${o}\nendobj\n`;
  });
  const xref = s.length;
  s += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n`;
  s += offsets.map((o) => `${String(o).padStart(10, '0')} 00000 n \n`).join('');
  s += `trailer\n<< /Size ${objs.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`;
  return new TextEncoder().encode(s);
}

/** 25 ft x 15 ft room in PDF user space at the given 1:N scale. */
function roomInPdfSpace(ratio: number): [number, number][] {
  const w = ((25 * 12) / ratio) * 72;
  const h = ((15 * 12) / ratio) * 72;
  const x = 300;
  const y = 400;
  return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]];
}

/** What the viewer stores: the click on the rendered canvas, divided by zoom. */
async function storedPoints(pdfPts: [number, number][], rotation: number, zoom: number) {
  const task = getDocument({ data: sheetPdf(rotation) });
  const doc = await task.promise;
  const page = await doc.getPage(1);
  expect(page.rotate).toBe(rotation);
  // Same call as the viewer's render effect: rotation comes from the page.
  const vp = page.getViewport({ scale: zoom });
  await task.destroy();
  return pdfPts.map(([px, py]) => {
    const [cx, cy] = vp.convertToViewportPoint(px, py);
    return { x: cx / zoom, y: cy / zoom };
  }) as { x: number; y: number }[];
}

function sqFt(points: { x: number; y: number }[], ratio: number) {
  return toRealArea(polygonAreaPixels(points), presetScale(ratio)) / SQ_FT;
}

function row(page: number, points: { x: number; y: number }[], ppu: number): MeasurementResponse {
  return {
    id: `m${page}`, project_id: 'p', document_id: 'd', page, type: 'area', group_name: 'G', group_color: null,
    annotation: null, points, measurement_value: 0, measurement_unit: 'm2', depth: null, volume: null,
    perimeter: null, count_value: null, scale_pixels_per_unit: ppu, linked_boq_position_id: null,
    metadata: { scale_calibrated: true }, created_by: 'u', created_at: '2026-12-16T10:00:00Z',
    updated_at: '2026-12-16T10:00:00Z', version: 1,
  } as MeasurementResponse;
}

describe('area polygon on a rotated page', () => {
  for (const rotation of [0, 90, 180, 270]) {
    for (const zoom of [1, 1.75]) {
      it(`25 x 15 ft is 375 sf at 1/4" and 1/8" (rotate ${rotation}, zoom ${zoom})`, async () => {
        expect(sqFt(await storedPoints(roomInPdfSpace(ARCH_QUARTER), rotation, zoom), ARCH_QUARTER)).toBeCloseTo(375, 6);
        expect(sqFt(await storedPoints(roomInPdfSpace(ARCH_EIGHTH), rotation, zoom), ARCH_EIGHTH)).toBeCloseTo(375, 6);
      });
    }

    it(`survives a reload and a scale change (rotate ${rotation})`, async () => {
      const pts = await storedPoints(roomInPdfSpace(ARCH_QUARTER), rotation, 1.5);
      const ppu = presetScale(ARCH_QUARTER).pixelsPerUnit;
      const reloaded = fromApiFormat(JSON.parse(JSON.stringify(row(3, pts, ppu))));
      expect(sqFt(reloaded.points, ARCH_QUARTER)).toBeCloseTo(375, 6);
      // Same geometry re-read at 1/8": four times the area, as on an unrotated page.
      const unrotated = await storedPoints(roomInPdfSpace(ARCH_QUARTER), 0, 1);
      expect(sqFt(reloaded.points, ARCH_EIGHTH)).toBeCloseTo(sqFt(unrotated, ARCH_EIGHTH), 6);
      expect(sqFt(reloaded.points, ARCH_EIGHTH)).toBeCloseTo(1500, 6);
    });
  }

  it('calibration distance on a rotated page gives the same scale as unrotated', async () => {
    // A 25 ft dimension calibrated on the sheet: the pixel length is rotation-free.
    const [a, b] = roomInPdfSpace(ARCH_QUARTER);
    for (const rotation of [90, 180, 270]) {
      const [p, q] = await storedPoints([a!, b!], rotation, 2);
      const ppu = Math.hypot(q!.x - p!.x, q!.y - p!.y) / (25 * 0.3048);
      expect(ppu).toBeCloseTo(presetScale(ARCH_QUARTER).pixelsPerUnit, 6);
    }
  });

  it('keeps a calibrated scale per page across a reload', () => {
    const quarter = presetScale(ARCH_QUARTER).pixelsPerUnit;
    const eighth = presetScale(ARCH_EIGHTH).pixelsPerUnit;
    const ps = pageScalesFromServer([row(1, [], quarter), row(2, [], eighth)]);
    expect(ps?.byPage[1]?.pixelsPerUnit).toBe(quarter);
    expect(ps?.byPage[2]?.pixelsPerUnit).toBe(eighth);
  });
});
