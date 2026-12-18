import { describe, expect, it } from 'vitest';
import { layersOfNewMarks, layersToRequest, seedVisibleLayerNames } from '../layer-seed';
import { fitExtents, formatZoomPercent } from '../viewport';
import type { DxfEntity } from '../../api';

describe('seedVisibleLayerNames', () => {
  const ready = { settled: true, drawingEntities: 42835 };

  it('waits for the unfiltered entity fetch on a reopen with markups', () => {
    expect(seedVisibleLayerNames({ settled: false, drawingEntities: 0 }, [{ name: 'USER_MARKUP' }], [{ name: 'USER_MARKUP' }])).toBeNull();
  });

  it('waits out an empty list cached while the drawing was converting', () => {
    // React Query serves the cached [] on a reopen and refetches behind it.
    expect(seedVisibleLayerNames({ settled: false, drawingEntities: 0 }, [], [{ name: 'USER_MARKUP' }])).toBeNull();
    expect(seedVisibleLayerNames({ settled: true, drawingEntities: 0 }, [], [{ name: 'USER_MARKUP' }])).toBeNull();
  });

  it('waits while a stale cached drawing is refetched', () => {
    expect(seedVisibleLayerNames({ settled: false, drawingEntities: 100 }, [], [{ name: 'A-WALL' }])).toBeNull();
  });

  it('seeds from the roster and the fresh fetch together', () => {
    const seed = seedVisibleLayerNames(ready, [{ name: 'USER_MARKUP' }], [{ name: 'A-WALL' }, { name: 'USER_MARKUP' }]);
    expect(seed && [...seed].sort()).toEqual(['A-WALL', 'USER_MARKUP']);
  });

  it('does not seed an empty set', () => {
    expect(seedVisibleLayerNames(ready, [], [])).toBeNull();
  });
});

describe('layersToRequest', () => {
  const set = new Set(['V-TREE', 'A-WALL']);

  it('filters only by a set seeded for the drawing on screen', () => {
    expect(layersToRequest(set, 'd1', 'd1')).toEqual(['A-WALL', 'V-TREE']);
  });

  it('fetches the whole drawing before the seed and after a switch', () => {
    expect(layersToRequest(set, null, 'd1')).toEqual([]);
    expect(layersToRequest(set, 'd0', 'd1')).toEqual([]);
    expect(layersToRequest(set, 'd1', null)).toEqual([]);
  });
});

describe('formatZoomPercent', () => {
  it('never reads 0% for a fitted millimetre plan', () => {
    expect(formatZoomPercent(0.0031)).toBe('0.31%');
    expect(formatZoomPercent(0.00001)).toBe('<0.01%');
    expect(formatZoomPercent(0)).toBe('<0.01%');
  });

  it('keeps whole percents at normal zoom', () => {
    expect(formatZoomPercent(1.234)).toBe('123%');
    expect(formatZoomPercent(0.025)).toBe('2.5%');
  });
});

describe('fitExtents', () => {
  it('ignores a far outlier and frames the plan', () => {
    const ents: DxfEntity[] = [];
    for (let i = 0; i < 200; i++) {
      ents.push({ id: `l${i}`, type: 'LINE', layer: '0', color: '#fff', start: { x: i, y: 0 }, end: { x: i, y: 100 } } as DxfEntity);
    }
    ents.push({ id: 'far', type: 'LINE', layer: '0', color: '#fff', start: { x: 1e7, y: 1e7 }, end: { x: 1e7, y: 1e7 } } as DxfEntity);
    const ext = fitExtents(ents);
    expect(ext.maxX).toBeLessThan(1000);
    expect(ext.maxY).toBeLessThan(1000);
  });
});

describe('layersOfNewMarks', () => {
  it('names the layers of marks that were not there before, legacy rows on the default layer', () => {
    const known = new Set(['a']);
    expect(layersOfNewMarks(known, [{ id: 'a', layer_name: 'HIDDEN' }])).toEqual([]);
    expect(
      layersOfNewMarks(known, [
        { id: 'a', layer_name: 'HIDDEN' },
        { id: 'b', layer_name: 'ANNOTATIONS' },
        { id: 'c', layer_name: null },
        { id: 'd', layer_name: 'ANNOTATIONS' },
      ]),
    ).toEqual(['ANNOTATIONS', 'USER_MARKUP']);
  });
});
