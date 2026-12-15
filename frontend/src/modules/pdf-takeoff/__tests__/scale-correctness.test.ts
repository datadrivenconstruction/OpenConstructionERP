// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import {
  ARCHITECTURAL_SCALES,
  COMMON_SCALES,
  ENGINEERING_SCALES,
  deriveScale,
  netAreaPixels,
  polygonAreaPixels,
  presetScale,
  toRealArea,
  cutHole,
} from '../data/scale-helpers';
import { parseLengthInput } from '../data/length-input';
import { fromApiFormat, pageScalesFromServer } from '../useMeasurementPersistence';
import type { MeasurementResponse } from '@/features/takeoff/api';
import { checkDimension } from '../../../features/takeoff/lib/scale/verify';
import { parseExpectedLength } from '../../../features/takeoff/lib/scale/verify';
import {
  compareToAnnotation,
  nearestAnnotation,
  parseAnnotationQuantity,
} from '../../../features/takeoff/lib/annotation-compare';
import type { TextLine } from '../../../features/takeoff/lib/scale/text';

const FT = 0.3048;
const SQ_FT = FT * FT;

function rect(wM: number, hM: number, ppu: number) {
  const w = wM * ppu;
  const h = hM * ppu;
  return [
    { x: 10, y: 10 },
    { x: 10 + w, y: 10 },
    { x: 10 + w, y: 10 + h },
    { x: 10, y: 10 + h },
  ];
}

describe('T1: polygon of known area at every preset scale', () => {
  const imperial = [...ARCHITECTURAL_SCALES, ...ENGINEERING_SCALES];
  it.each(imperial.map((s) => [s.label, s.ratio] as const))('imperial %s: 600 sq ft within 0.1 %%', (_label, ratio) => {
    const scale = presetScale(ratio);
    const pts = rect(30 * FT, 20 * FT, scale.pixelsPerUnit);
    const m2 = toRealArea(polygonAreaPixels(pts), scale);
    expect(Math.abs(m2 / SQ_FT - 600) / 600).toBeLessThan(0.001);
  });
  it.each(COMMON_SCALES.map((s) => [s.label, s.ratio] as const))('metric %s: 96 m2 within 0.1 %%', (_label, ratio) => {
    const scale = presetScale(ratio);
    const m2 = toRealArea(polygonAreaPixels(rect(12, 8, scale.pixelsPerUnit)), scale);
    expect(Math.abs(m2 - 96) / 96).toBeLessThan(0.001);
  });
  it('lists the RFC architectural and engineering scales', () => {
    expect(ARCHITECTURAL_SCALES).toHaveLength(11);
    expect(ENGINEERING_SCALES.map((s) => s.label)).toEqual(['1" = 10\'', '1" = 20\'', '1" = 30\'', '1" = 40\'', '1" = 50\'', '1" = 60\'', '1" = 100\'']);
    const quarter = ARCHITECTURAL_SCALES.find((s) => s.label.startsWith('1/4"'))!;
    // 1/4" per foot is 18 PDF points per foot.
    expect(presetScale(quarter.ratio).pixelsPerUnit * FT).toBeCloseTo(18, 9);
  });
});

describe('T2: two-point calibration with typed lengths and a check dimension', () => {
  it.each([
    ["15'", 15 * FT],
    ['15 ft', 15 * FT],
    ['15\'-6"', 15.5 * FT],
    ['186 in', 186 * 0.0254],
    ['186"', 186 * 0.0254],
    ['4.72 m', 4.72],
    ['3600 mm', 3.6],
  ])('reads %s', (text, metres) => {
    expect(parseLengthInput(text)).toBeCloseTo(metres, 9);
  });
  it('treats a bare number in the selected unit and rejects nonsense', () => {
    expect(parseLengthInput('15', 'ft')).toBeCloseTo(15 * FT, 9);
    expect(parseLengthInput('abc')).toBeNull();
    expect(parseLengthInput('')).toBeNull();
    expect(parseLengthInput('0')).toBeNull();
  });
  it('15 ft is the same length however it is typed', () => {
    const a = parseLengthInput("15'")!;
    expect(parseLengthInput('15 ft')).toBeCloseTo(a, 12);
    expect(parseLengthInput('180 in')).toBeCloseTo(a, 12);
  });
  it('derives the scale from 15 ft and warns when a check dimension is more than 1 % off', () => {
    const pixels = 15 * 18; // 1/4" = 1'-0": 18 points per foot
    const scale = deriveScale(pixels, parseLengthInput("15'")!);
    expect(scale.pixelsPerUnit * FT).toBeCloseTo(18, 9);
    // A second dimension of 20 ft that measures 20.1 ft: 0.5 %, accepted.
    const ok = checkDimension(20 * 18 * 1.005, scale.pixelsPerUnit, parseExpectedLength("20'", 'm')!);
    expect(ok?.verdict).not.toBe('off');
    // 20.4 ft is 2 % off: warn.
    const bad = checkDimension(20 * 18 * 1.02, scale.pixelsPerUnit, parseExpectedLength("20'", 'm')!);
    expect(bad?.verdict).toBe('off');
    // 1.5 % is also above the 1 % tolerance.
    expect(checkDimension(20 * 18 * 1.015, scale.pixelsPerUnit, parseExpectedLength("20'", 'm')!)?.verdict).toBe('off');
  });
  it('the check dimension reads unit words as well as marks', () => {
    expect(parseExpectedLength('15 ft', 'm')).toBeCloseTo(15 * FT, 9);
    expect(parseExpectedLength('186 in', 'm')).toBeCloseTo(186 * 0.0254, 9);
  });
});

describe('T3: the reported polygon reads 375 sq ft on the drawing scale', () => {
  // Anonymised geometry of the reported measurement, PDF points.
  const pts = [
    [684.56, 817.38], [1020.14, 817.38], [1021.16, 848.64], [1012.76, 848.64], [1012.76, 920.52],
    [1017.92, 920.52], [1017.92, 946.86], [982.04, 946.86], [982.04, 1211.34], [684.56, 1211.04],
  ].map(([x, y]) => ({ x: x!, y: y! }));
  const sf = (ppu: number) => toRealArea(polygonAreaPixels(pts), { pixelsPerUnit: ppu, unitLabel: 'm' }) / SQ_FT;
  it('shows how 130, 300 and 375 arise', () => {
    const quarter = ARCHITECTURAL_SCALES.find((s) => s.label.startsWith('1/4"'))!;
    expect(sf(presetScale(quarter.ratio).pixelsPerUnit)).toBeCloseTo(375, 0);
    expect(sf(100)).toBeCloseTo(130.8, 1);
    expect(sf(66.16797659966576)).toBeCloseTo(298.7, 1);
  });
});

describe('R9: compare to annotation', () => {
  const line = (str: string, cx: number, cy: number): TextLine => ({
    str, x: cx, y: cy, w: 40, h: 8, angle: 0, bbox: [cx - 20, cy - 4, cx + 20, cy + 4], cx, cy,
  });
  const shape = [{ x: 100, y: 100 }, { x: 300, y: 100 }, { x: 300, y: 250 }, { x: 100, y: 250 }];
  it('reads the quantities a drawing prints', () => {
    expect(parseAnnotationQuantity('375 SF')?.si).toBeCloseTo(375 * SQ_FT, 9);
    expect(parseAnnotationQuantity('AREA = 1,250 sq ft')?.si).toBeCloseTo(1250 * SQ_FT, 9);
    expect(parseAnnotationQuantity('120 LF')?.kind).toBe('length');
    expect(parseAnnotationQuantity('SCALE 1/4" = 1\'-0"')).toBeNull();
  });
  it('finds the nearest matching text and flags more than 2 %', () => {
    const lines = [line('SCALE 1/8"', 200, 175), line('375 SF', 210, 180), line('900 SF', 900, 900)];
    const q = nearestAnnotation(lines, shape, 'area');
    expect(q?.text).toBe('375 SF');
    expect(compareToAnnotation(375.5 * SQ_FT, q!.si)?.flagged).toBe(false);
    const bad = compareToAnnotation(300 * SQ_FT, q!.si);
    expect(bad?.flagged).toBe(true);
    expect(bad?.diffPct).toBeCloseTo(-20, 6);
  });
  it('ignores a figure of another kind or far away', () => {
    expect(nearestAnnotation([line('120 LF', 200, 175)], shape, 'area')).toBeNull();
    expect(nearestAnnotation([line('375 SF', 2000, 2000)], shape, 'area')).toBeNull();
  });
});

describe('R8: a page scale rebuilt from rows follows the rows, not the last one', () => {
  const row = (id: string, page: number, ppu: number, updated: string): MeasurementResponse =>
    ({
      id, project_id: 'p', document_id: 'd', page, type: 'area', group_name: 'G', group_color: null,
      annotation: null, points: [], measurement_value: 1, measurement_unit: 'm2', depth: null,
      volume: null, perimeter: null, count_value: null, scale_pixels_per_unit: ppu,
      linked_boq_position_id: null, metadata: { scale_calibrated: true }, created_by: 'u',
      created_at: updated, updated_at: updated, version: 3,
    }) as MeasurementResponse;

  it('takes the ratio most rows of the page agree on', () => {
    const ps = pageScalesFromServer([
      row('a', 1, 59.0551, '2026-12-14T10:00:00Z'),
      row('b', 1, 59.0551, '2026-12-14T10:01:00Z'),
      row('c', 1, 66.168, '2026-12-14T10:02:00Z'),
    ]);
    expect(ps?.byPage[1]?.pixelsPerUnit).toBe(59.0551);
  });
  it('a tie goes to the newest row and an uncalibrated page stays out', () => {
    const rows = [
      row('a', 1, 59.0551, '2026-12-14T10:00:00Z'),
      row('b', 1, 66.168, '2026-12-14T10:05:00Z'),
      { ...row('c', 2, 100, '2026-12-14T10:00:00Z'), metadata: { scale_calibrated: false } },
    ];
    const ps = pageScalesFromServer(rows);
    expect(ps?.byPage[1]?.pixelsPerUnit).toBe(66.168);
    expect(ps?.byPage[2]).toBeUndefined();
  });
  it('keeps the server version and the drawing annotation when a row is read back', () => {
    const r = { ...row('a', 1, 59.0551, '2026-12-14T10:00:00Z'), metadata: { drawing_annotation: { text: '375 SF' } } };
    const m = fromApiFormat(r as MeasurementResponse);
    expect(m.version).toBe(3);
    expect(m.drawingAnnotation).toBe('375 SF');
  });
});

describe('R6: holes are subtracted from an area', () => {
  const outer = [{ x: 0, y: 0 }, { x: 100, y: 0 }, { x: 100, y: 100 }, { x: 0, y: 100 }];
  const hole = [{ x: 10, y: 10 }, { x: 30, y: 10 }, { x: 30, y: 30 }, { x: 10, y: 30 }];
  it('nets the area and never goes below zero', () => {
    expect(netAreaPixels(outer, [hole])).toBe(10000 - 400);
    expect(netAreaPixels(outer)).toBe(10000);
    const big = [{ x: -5, y: -5 }, { x: 50, y: -5 }, { x: 50, y: 500 }, { x: -5, y: 500 }, { x: -5, y: -5 }];
    expect(netAreaPixels(outer, [big, big, big, big, big, big, big, big, big, big, big])).toBe(0);
  });
  it('carries the holes through a server row', () => {
    const r = {
      id: 'h', project_id: 'p', document_id: 'd', page: 1, type: 'area', group_name: 'G', group_color: null,
      annotation: null, points: outer, measurement_value: 96, measurement_unit: 'm2', depth: null, volume: null,
      perimeter: null, count_value: null, scale_pixels_per_unit: 10, linked_boq_position_id: null,
      metadata: { holes: [hole] }, created_by: 'u', created_at: '', updated_at: '', version: 1,
    } as MeasurementResponse;
    expect(fromApiFormat(r).holes).toEqual([hole]);
  });
});

describe('cutHole (R6)', () => {
  const scale = { pixelsPerUnit: 10, unit: 'm', unitLabel: 'm' } as unknown as Parameters<typeof cutHole>[2];
  const square = (x: number, y: number, s: number) => [
    { x, y },
    { x: x + s, y },
    { x: x + s, y: y + s },
    { x, y: y + s },
  ];
  const area: { type: string; points: { x: number; y: number }[]; holes?: { x: number; y: number }[][]; value: number; label: string } = {
    type: 'area',
    points: square(0, 0, 100),
    value: 100,
    label: '',
  };

  it('subtracts the opening from the stored area and keeps the hole', () => {
    const out = cutHole(area, square(10, 10, 20), scale);
    expect(out.holes).toHaveLength(1);
    expect(out.value).toBeCloseTo(100 - 4, 6);
    expect(out.label).toContain('96');
  });

  it('a second hole adds to the first', () => {
    const once = cutHole(area, square(10, 10, 20), scale);
    const twice = cutHole(once, square(50, 50, 10), scale);
    expect(twice.holes).toHaveLength(2);
    expect(twice.value).toBeCloseTo(100 - 4 - 1, 6);
  });

  it('leaves non-area measurements untouched', () => {
    const line = { ...area, type: 'distance' };
    expect(cutHole(line, square(10, 10, 20), scale)).toBe(line);
  });
});
