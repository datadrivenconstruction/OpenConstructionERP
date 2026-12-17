import { describe, expect, it } from 'vitest';
import { seedVisibleLayerNames } from '../layer-seed';
import { fitExtents, formatZoomPercent } from '../viewport';
import type { DxfEntity } from '../../api';

describe('seedVisibleLayerNames', () => {
  it('waits for the unfiltered entity fetch on a reopen with markups', () => {
    expect(seedVisibleLayerNames(false, [{ name: 'USER_MARKUP' }], [{ name: 'USER_MARKUP' }])).toBeNull();
  });

  it('seeds from the roster and the fresh fetch together', () => {
    const seed = seedVisibleLayerNames(true, [{ name: 'USER_MARKUP' }], [{ name: 'A-WALL' }, { name: 'USER_MARKUP' }]);
    expect(seed && [...seed].sort()).toEqual(['A-WALL', 'USER_MARKUP']);
  });

  it('does not seed an empty set', () => {
    expect(seedVisibleLayerNames(true, [], [])).toBeNull();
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
