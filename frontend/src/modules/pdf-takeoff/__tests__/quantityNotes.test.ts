import { describe, expect, it } from 'vitest';
import {
  nearestDrawn,
  nextNoteOrdinal,
  noteToMeasurement,
  notePositionMetadata,
  type QuantityNote,
} from '../../../features/takeoff/lib/quantity-notes';

const SF = 0.09290304;

const driveway: QuantityNote = {
  page: 1,
  description: 'DRIVEWAY',
  quantity: 375,
  unit: 'ft2',
  kind: 'area',
  si_value: 375 * SF,
  text: '375 SF',
  bbox: [120, 90, 160, 100],
  confidence: 0.9,
};

const square = (x: number, y: number, s: number) => [
  { x, y },
  { x: x + s, y },
  { x: x + s, y: y + s },
  { x, y: y + s },
];

describe('nearestDrawn', () => {
  it('pairs a note with the area drawn around it and reports the difference', () => {
    const m = nearestDrawn(driveway, [
      { id: 'a', type: 'area', page: 1, value: 361 * SF, unit: 'm²', points: square(80, 60, 120) },
    ]);
    expect(m?.measurementId).toBe('a');
    expect(m?.drawnInNoteUnit).toBeCloseTo(361, 6);
    expect(m?.comparison.diffPct).toBeCloseTo(((361 - 375) / 375) * 100, 6);
    expect(m?.comparison.flagged).toBe(true);
  });

  it('ignores other pages, other kinds, far shapes and note-made measurements', () => {
    const shapes = [
      { id: 'p2', type: 'area', page: 2, value: 30, unit: 'm²', points: square(80, 60, 120) },
      { id: 'len', type: 'distance', page: 1, value: 30, unit: 'm', points: square(80, 60, 120) },
      { id: 'far', type: 'area', page: 1, value: 30, unit: 'm²', points: square(600, 600, 50) },
      { id: 'note', type: 'area', page: 1, value: 30, unit: 'm²', points: square(80, 60, 120), quantitySource: 'annotation' },
    ];
    expect(nearestDrawn(driveway, shapes)).toBeNull();
  });

  it('does not flag a measurement within 2 %', () => {
    const m = nearestDrawn(driveway, [
      { id: 'a', type: 'area', page: 1, value: 378 * SF, unit: 'm²', points: square(80, 60, 120) },
    ]);
    expect(m?.comparison.flagged).toBe(false);
  });
});

describe('noteToMeasurement', () => {
  it('stores the printed quantity in the metric unit with one anchor point', () => {
    const d = noteToMeasurement(driveway);
    expect(d.type).toBe('area');
    expect(d.unit).toBe('m²');
    expect(d.value).toBeCloseTo(34.8386, 4);
    expect(d.points).toEqual([{ x: 140, y: 95 }]);
  });

  it('maps a run to a distance and a count to whole pieces', () => {
    expect(noteToMeasurement({ ...driveway, kind: 'length', unit: 'ft', quantity: 15, si_value: 4.572 }).type).toBe('distance');
    const c = noteToMeasurement({ ...driveway, kind: 'count', unit: 'pcs', quantity: 6, si_value: 6 });
    expect([c.type, c.value, c.unit]).toEqual(['count', 6, 'pcs']);
  });
});

describe('BOQ drafts', () => {
  it('numbers after the existing drawing-note ordinals', () => {
    expect(nextNoteOrdinal(['01.001', 'DN.002', 'DN.010'])).toBe('DN.011');
    expect(nextNoteOrdinal([], 2)).toBe('DN.003');
  });

  it('carries document and page provenance', () => {
    expect(notePositionMetadata(driveway, 'doc-1')).toEqual({
      takeoff_source: 'annotation',
      takeoff_document_id: 'doc-1',
      takeoff_page: 1,
      annotation_text: '375 SF',
      annotation_bbox: [120, 90, 160, 100],
    });
  });
});
