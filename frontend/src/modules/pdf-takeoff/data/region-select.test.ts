// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect, afterEach } from 'vitest';
import { clientPolygonToPage, countMeasurementsInRegion, pdfRegionShape, regionAreaM2 } from './region-select';

describe('PDF region selection', () => {
  const rect = { left: 100, top: 50 };
  const client = [{ x: 300, y: 250 }, { x: 500, y: 250 }, { x: 500, y: 450 }];

  afterEach(() => {
    Object.defineProperty(window, 'devicePixelRatio', { value: 1, configurable: true });
  });

  it('maps client points to the same page points whatever the device pixel ratio', () => {
    Object.defineProperty(window, 'devicePixelRatio', { value: 1, configurable: true });
    const a = clientPolygonToPage(client, rect, 2);
    Object.defineProperty(window, 'devicePixelRatio', { value: 2, configurable: true });
    const b = clientPolygonToPage(client, rect, 2);
    expect(a).toEqual([{ x: 100, y: 100 }, { x: 200, y: 100 }, { x: 200, y: 200 }]);
    expect(b).toEqual(a);
  });

  it('builds bbox and area of a rectangle from its two corners', () => {
    const shape = pdfRegionShape([{ x: 10, y: 20 }, { x: 110, y: 220 }], 'rect');
    expect(shape.bbox).toEqual([10, 20, 110, 220]);
    expect(shape.area).toBe(20000);
  });

  it('counts the measurements of the page with a point inside', () => {
    const outline = pdfRegionShape([{ x: 0, y: 0 }, { x: 100, y: 100 }], 'rect').outline;
    const ms = [
      { page: 1, points: [{ x: 10, y: 10 }] },
      { page: 1, points: [{ x: 500, y: 500 }] },
      { page: 2, points: [{ x: 10, y: 10 }] },
    ];
    expect(countMeasurementsInRegion(ms, 1, outline)).toBe(1);
  });

  it('gives no area for an uncalibrated page', () => {
    expect(regionAreaM2(400, 0)).toBeNull();
    expect(regionAreaM2(400, 10)).toBe(4);
  });
});
