// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect } from 'vitest';
import { clientPolygonToWorld, countEntitiesInRegion } from '../region-select';

describe('DWG region selection', () => {
  it('converts client points to world units with Y up', () => {
    const vp = { offsetX: 10, offsetY: 100, scale: 2 };
    const out = clientPolygonToWorld([{ x: 60, y: 60 }, { x: 110, y: 20 }], { left: 50, top: 10 }, vp);
    expect(out).toEqual([
      { x: 0, y: 25 },
      { x: 25, y: 45 },
    ]);
  });

  it('counts only shown entities with a point inside', () => {
    const outline = [{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 10, y: 10 }, { x: 0, y: 10 }];
    const ents = [
      { id: 'a', layer: 'L1', start: { x: 1, y: 1 }, end: { x: 50, y: 50 } },
      { id: 'b', layer: 'L2', vertices: [{ x: 2, y: 2 }] },
      { id: 'c', layer: 'L1', start: { x: 99, y: 99 } },
      { id: 'd', layer: 'L1', start: { x: 3, y: 3 } },
    ];
    expect(countEntitiesInRegion(ents, new Set(['L1']), new Set(['d']), outline)).toBe(1);
  });
});
