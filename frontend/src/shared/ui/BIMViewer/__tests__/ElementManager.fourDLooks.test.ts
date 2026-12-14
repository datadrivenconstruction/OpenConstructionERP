import { describe, expect, it, vi } from 'vitest';
import * as THREE from 'three';
import { ElementManager, type BIMElementData } from '../ElementManager';
import type { SceneManager } from '../SceneManager';
import { DEFAULT_APPEARANCE, lookTable, taskTypeCode } from '../fourDTaskTypes';

function setup() {
  const scene = { scene: new THREE.Scene(), requestRender: vi.fn(), zoomToFit: vi.fn() } as unknown as SceneManager;
  const mgr = new ElementManager(scene);
  const els: BIMElementData[] = [0, 1].map((i) => ({
    id: `el-${i}`,
    name: `E${i}`,
    element_type: 'Walls',
    discipline: 'architectural',
    bounding_box: { min_x: i, min_y: 0, min_z: 0, max_x: i + 1, max_y: 1, max_z: 1 },
  }));
  mgr.loadElements(els, { skipPlaceholders: false });
  const meshMap = (mgr as unknown as { meshMap: Map<string, THREE.Mesh> }).meshMap;
  return { mgr, mesh: (id: string) => meshMap.get(id)!, ids: els.map((e) => e.id) };
}

const TABLE = lookTable(DEFAULT_APPEARANCE);
const DEMOLISH = taskTypeCode('demolish');
const TEMPORARY = taskTypeCode('temporary');

describe('ElementManager.apply4dLooks', () => {
  it('demolish: marked red while torn down, then hidden', () => {
    const { mgr, mesh, ids } = setup();
    const types = Uint8Array.from([DEMOLISH, DEMOLISH]);
    mgr.apply4dLooks(ids, Uint8Array.from([2, 1]), types, null, TABLE);
    const red = mesh('el-0').material as THREE.MeshStandardMaterial;
    expect(red.color.getHexString()).toBe('ef4444');
    expect(red.opacity).toBeCloseTo(0.7);
    expect(mesh('el-0').visible).toBe(true);
    expect(mesh('el-1').visible).toBe(true);
    mgr.apply4dLooks(ids, Uint8Array.from([3, 1]), types, [0], TABLE);
    expect(mesh('el-0').visible).toBe(false);
    expect(mesh('el-1').visible).toBe(true);
  });

  it('temporary: hidden before, yellow during, hidden after; scrubbing back shows it again', () => {
    const { mgr, mesh, ids } = setup();
    const types = Uint8Array.from([TEMPORARY, TEMPORARY]);
    mgr.apply4dLooks(ids, Uint8Array.from([1, 1]), types, null, TABLE);
    expect(mesh('el-0').visible).toBe(false);
    mgr.apply4dLooks(ids, Uint8Array.from([2, 1]), types, [0], TABLE);
    expect(mesh('el-0').visible).toBe(true);
    expect((mesh('el-0').material as THREE.MeshStandardMaterial).color.getHexString()).toBe('facc15');
    mgr.apply4dLooks(ids, Uint8Array.from([3, 1]), types, [0], TABLE);
    expect(mesh('el-0').visible).toBe(false);
    mgr.apply4dLooks(ids, Uint8Array.from([1, 1]), types, [0], TABLE);
    expect(mesh('el-0').visible).toBe(false);
    mgr.apply4dLooks(ids, Uint8Array.from([2, 1]), types, [0], TABLE);
    expect(mesh('el-0').visible).toBe(true);
  });

  it('does not reveal an element the user hid', () => {
    const { mgr, mesh, ids } = setup();
    const types = Uint8Array.from([TEMPORARY, TEMPORARY]);
    mgr.hideElements(new Set(['el-0']));
    mgr.apply4dLooks(ids, Uint8Array.from([1, 1]), types, null, TABLE);
    mgr.apply4dLooks(ids, Uint8Array.from([2, 1]), types, [0], TABLE);
    expect(mesh('el-0').visible).toBe(false);
  });

  it('a colour reset brings 4D-hidden elements back', () => {
    const { mgr, mesh, ids } = setup();
    mgr.apply4dLooks(ids, Uint8Array.from([3, 3]), Uint8Array.from([DEMOLISH, DEMOLISH]), null, TABLE);
    expect(mesh('el-1').visible).toBe(false);
    mgr.resetColors();
    expect(mesh('el-0').visible).toBe(true);
    expect(mesh('el-1').visible).toBe(true);
  });

  it('uses the construct look for every row when no types are given', () => {
    const { mgr, mesh, ids } = setup();
    mgr.apply4dLooks(ids, Uint8Array.from([1, 2]), null, null, TABLE);
    expect((mesh('el-0').material as THREE.MeshStandardMaterial).opacity).toBeCloseTo(0.2);
    expect((mesh('el-1').material as THREE.MeshStandardMaterial).color.getHexString()).toBe('f59e0b');
  });
});
