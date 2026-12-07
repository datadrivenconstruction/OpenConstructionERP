import { describe, expect, it } from 'vitest';
import { isOneClickEnabled, polygonArea, roomToMeasurements, unitsPerMetre, wallToMeasurement } from '../convert';
import { REASON_PLURAL, reasonParams } from '../reasons';
import { reverseOperation, applyOperation } from '../../takeoff-undo';
import type { RoomProposal, WallProposal } from '../types';

const sq = (x: number, y: number, s: number) => [{ x, y }, { x: x + s, y }, { x: x + s, y: y + s }, { x, y: y + s }];

const room = (over: Partial<RoomProposal> = {}): RoomProposal => ({
  kind: 'room', outer: sq(0, 0, 100), holes: [sq(10, 10, 10)], area: 9900, perimeter: 400, confidence: 0.9, mode: 'walls',
  gaps: [], islands: [{ kind: 'column', polygon: sq(10, 10, 10), area: 100, subtracted: true }], reasons: [],
  drawnShare: 1, floorHatch: null, key: 'k', ...over,
});

const ctx = (ppu: number, unit = 'm', suggested = false) => {
  let n = 0;
  return {
    scale: { pixelsPerUnit: ppu, unitLabel: unit }, page: 2, group: 'G', newId: () => `id${++n}`,
    annotation: 'Area 1', suggested, format: (v: number, u: string) => `${v.toFixed(2)} ${u}`,
  };
};

describe('convert', () => {
  it('unitsPerMetre handles metric, imperial and uncalibrated scales', () => {
    expect(unitsPerMetre({ pixelsPerUnit: 50, unitLabel: 'm' })).toBe(50);
    expect(unitsPerMetre({ pixelsPerUnit: 0.05, unitLabel: 'mm' })).toBeCloseTo(50);
    expect(unitsPerMetre({ pixelsPerUnit: 15.24, unitLabel: 'ft' })).toBeCloseTo(50);
    expect(unitsPerMetre({ pixelsPerUnit: 0, unitLabel: 'm' })).toBeNull();
    expect(unitsPerMetre({ pixelsPerUnit: 10, unitLabel: 'furlong' })).toBeNull();
    expect(unitsPerMetre(null)).toBeNull();
  });

  it('stores gross outline plus one deduction row per subtracted island', () => {
    const { room: m, deductions } = roomToMeasurements(room(), ctx(10));
    expect(m.points).toHaveLength(4);
    expect(m.value).toBeCloseTo(100); // 100x100 viewer units at 10 per metre
    expect(m.unit).toBe('m\u00B2');
    expect(m.suggested).toBeUndefined();
    expect(deductions).toHaveLength(1);
    expect(deductions[0]!.isDeduction).toBe(true);
    expect(deductions[0]!.value).toBeCloseTo(1);
    expect(m.value - deductions[0]!.value).toBeCloseTo(99);
  });

  it('marks proposals as suggested and keeps the confidence', () => {
    const { room: m, deductions } = roomToMeasurements(room(), ctx(10, 'm', true));
    expect(m.suggested).toBe(true);
    expect(deductions[0]!.suggested).toBe(true);
    expect(m.confidence).toBe(0.9);
  });

  it('works in feet and with a rotated outline', () => {
    const tri = [{ x: 0, y: 0 }, { x: 30, y: 40 }, { x: 0, y: 40 }];
    expect(polygonArea(tri)).toBe(600);
    const { room: m } = roomToMeasurements(room({ outer: tri, holes: [], islands: [] }), ctx(10, 'ft'));
    expect(m.value).toBeCloseTo(6);
    expect(m.unit).toBe('ft\u00B2');
  });

  it('uncalibrated scale yields zero value, not NaN', () => {
    const { room: m } = roomToMeasurements(room(), ctx(0));
    expect(m.value).toBe(0);
    expect(Number.isFinite(m.value)).toBe(true);
  });

  it('wall becomes a distance with thickness in the notes', () => {
    const w: WallProposal = { kind: 'wall', x1: 0, y1: 0, x2: 30, y2: 40, length: 50, thickness: 2.5, confidence: 0.85, hatch: null };
    const m = wallToMeasurement(w, ctx(10));
    expect(m.type).toBe('distance');
    expect(m.value).toBeCloseTo(5);
    expect(m.notes).toContain('0.250');
  });

  it('flag is off unless opted in', () => {
    localStorage.removeItem('oe_takeoff_oneclick');
    expect(isOneClickEnabled()).toBe(false);
    localStorage.setItem('oe_takeoff_oneclick', '1');
    expect(isOneClickEnabled()).toBe(true);
    localStorage.removeItem('oe_takeoff_oneclick');
  });

  it('reason params render as whole percentages and one-decimal metres', () => {
    expect(reasonParams({ share: 0.126, lengthM: 2.04, count: 3 })).toEqual({ share: 13, lengthM: '2.0', count: 3 });
    expect(reasonParams({ ratio: 0.9 })).toEqual({ share: 10 });
    expect(Object.keys(REASON_PLURAL)).toContain('closed_door');
  });

  it('batch add is reversed and re-applied in one step', () => {
    const a = roomToMeasurements(room(), ctx(10)).room;
    const b = { ...a, id: 'other' };
    const keep = { ...a, id: 'keep' };
    const op = { kind: 'add_measurements' as const, measurements: [a, b] };
    const st = { measurements: [keep, a, b], activePoints: [] };
    const undone = reverseOperation(st, op);
    expect(undone.measurements.map((m) => m.id)).toEqual(['keep']);
    expect(applyOperation(undone, op).measurements.map((m) => m.id)).toEqual(['keep', a.id, 'other']);
  });
});
