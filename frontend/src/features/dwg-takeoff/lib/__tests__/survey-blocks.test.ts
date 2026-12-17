import { describe, expect, it } from 'vitest';
import { expandBlockReferences, groupBlockDefinitions } from '../blocks';
import { isLayerVisible, layoutNames, sceneEntities } from '../dxf-renderer';
import { quantifyByLayer } from '../auto-quantify';
import type { DxfEntity } from '../../api';

// Shape of a site survey export: trees, walls and the property line live only
// inside one site block, placed twice in model space. Members carry `block`
// and no layout; the INSERTs carry the sheet.
function survey(): DxfEntity[] {
  const m = (id: string, over: Partial<DxfEntity>): DxfEntity =>
    ({ id, type: 'LINE', layer: '0', color: '#fff', block: 'SITE', ...over }) as DxfEntity;
  return [
    m('t1', { type: 'CIRCLE', layer: 'V-TREE', start: { x: 10, y: 10 }, radius: 2 }),
    m('t2', { type: 'CIRCLE', layer: 'V-TREE', start: { x: 30, y: 10 }, radius: 3 }),
    m('w1', {
      type: 'LWPOLYLINE',
      layer: 'V-WALL',
      vertices: [{ x: 0, y: 0 }, { x: 40, y: 0 }],
    }),
    m('p1', { layer: 'V-PROP LINE', start: { x: 0, y: 50 }, end: { x: 100, y: 50 } }),
    m('z1', { layer: '0', start: { x: 0, y: 0 }, end: { x: 0, y: 5 } }),
    { id: 'i1', type: 'INSERT', layer: 'BASE', color: '#fff', layout: 'Model', block_name: 'SITE', start: { x: 0, y: 0 } } as DxfEntity,
    { id: 'i2', type: 'INSERT', layer: 'BASE', color: '#fff', layout: 'Model', block_name: 'SITE', start: { x: 500, y: 0 } } as DxfEntity,
    { id: 'x1', type: 'LINE', layer: 'TITLE', color: '#fff', layout: 'Layout1', start: { x: 0, y: 0 }, end: { x: 1, y: 0 } } as DxfEntity,
  ];
}

describe('survey content inside blocks', () => {
  const all = survey();
  const defs = groupBlockDefinitions(all);
  const layouts = layoutNames(all);
  const scene = sceneEntities(all, layouts, null);
  const placed = expandBlockReferences(scene, defs);

  it('places every member once per reference, on model space', () => {
    expect(layouts).toEqual(['Model', 'Layout1']);
    expect(placed).toHaveLength(10);
    expect(placed.every((e) => e.layout === 'Model' && !e.block)).toBe(true);
  });

  it('keeps a member on its own layer, layer 0 takes the reference', () => {
    const byLayer = (l: string) => placed.filter((e) => e.layer === l).length;
    expect(byLayer('V-TREE')).toBe(4);
    expect(byLayer('V-WALL')).toBe(2);
    expect(byLayer('V-PROP LINE')).toBe(2);
    expect(byLayer('BASE')).toBe(2);
    expect(placed.every((e) => e.host_layer === 'BASE')).toBe(true);
  });

  it('hides a copy when either its own layer or the reference layer is off', () => {
    const tree = placed.find((e) => e.layer === 'V-TREE')!;
    expect(isLayerVisible(tree, new Set(['BASE', 'V-TREE']))).toBe(true);
    expect(isLayerVisible(tree, new Set(['BASE']))).toBe(false);
    expect(isLayerVisible(tree, new Set(['V-TREE']))).toBe(false);
  });

  it('counts and measures the placed survey layers', () => {
    const rows = quantifyByLayer(scene.concat(placed));
    const row = (l: string) => rows.find((r) => r.layer === l);
    expect(row('V-TREE')?.count).toBe(4);
    expect(row('V-PROP LINE')?.length).toBeCloseTo(200);
  });
});
