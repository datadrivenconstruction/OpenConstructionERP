import { describe, expect, it } from 'vitest';
import { isModelSpaceName, layoutNames, normalizeSheets, sceneEntities } from '../dxf-renderer';
import type { DxfEntity } from '../../api';

const line = (id: string, over: Partial<DxfEntity>): DxfEntity =>
  ({ id, type: 'LINE', layer: 'L', color: '#fff', start: { x: 0, y: 0 }, end: { x: 1, y: 0 }, ...over }) as DxfEntity;

describe('model space under another name', () => {
  it('recognises the spellings exporters write', () => {
    for (const n of ['Model', 'MODEL', '*Model_Space', '*MODEL_SPACE', ' model ']) {
      expect(isModelSpaceName(n)).toBe(true);
    }
    for (const n of ['Layout1', '*Paper_Space', '', null, undefined]) {
      expect(isModelSpaceName(n)).toBe(false);
    }
  });

  it('draws and counts entities with no layout alongside model space', () => {
    const raw = [
      line('a', { layout: 'Model' }),
      line('b', {}),
      line('c', { layout: '' }),
      line('d', { layout: 'Layout1' }),
      line('m', { layer: '0', block: 'TREE' }),
    ];
    const all = normalizeSheets(raw);
    const layouts = layoutNames(all);
    expect(layouts).toEqual(['Model', 'Layout1']);
    expect(sceneEntities(all, layouts, null).map((e) => e.id)).toEqual(['a', 'b', 'c']);
    expect(all.find((e) => e.id === 'm')!.layout).toBeUndefined();
  });

  it('merges every model space alias under the name the file uses', () => {
    const raw = [
      line('a', { layout: '*Model_Space' }),
      line('b', { layout: '*MODEL_SPACE' }),
      line('c', { layout: 'MODEL' }),
      line('d', { layout: '*Paper_Space' }),
    ];
    const all = normalizeSheets(raw);
    expect(layoutNames(all)).toEqual(['*Model_Space', '*Paper_Space']);
    expect(sceneEntities(all, layoutNames(all), null)).toHaveLength(3);
  });

  it('files strays under Model when only paper space is named', () => {
    const all = normalizeSheets([line('a', {}), line('b', { layout: 'Layout1' })]);
    expect(layoutNames(all)).toEqual(['Model', 'Layout1']);
  });

  it('leaves a clean or sheet-less list untouched', () => {
    const clean = [line('a', { layout: 'Model' }), line('b', { layout: 'Layout1' })];
    expect(normalizeSheets(clean)).toBe(clean);
    const loose = [line('a', {}), line('b', {})];
    expect(normalizeSheets(loose)).toBe(loose);
  });
});
