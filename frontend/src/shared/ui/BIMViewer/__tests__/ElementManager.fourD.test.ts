import { describe, expect, it, vi } from 'vitest';
import * as THREE from 'three';
import { ElementManager, type BIMElementData } from '../ElementManager';
import type { SceneManager } from '../SceneManager';

const STYLE = {
  notStarted: new THREE.Color('#9ca3af'),
  inProgress: new THREE.Color('#f59e0b'),
  notStartedOpacity: 0.2,
};

function setup(n: number) {
  const scene = { scene: new THREE.Scene(), requestRender: vi.fn(), zoomToFit: vi.fn() } as unknown as SceneManager;
  const mgr = new ElementManager(scene);
  const els: BIMElementData[] = Array.from({ length: n }, (_, i) => ({
    id: `el-${i}`,
    name: `E${i}`,
    element_type: 'Walls',
    discipline: 'architectural',
    bounding_box: { min_x: i, min_y: 0, min_z: 0, max_x: i + 1, max_y: 1, max_z: 1 },
  }));
  mgr.loadElements(els, { skipPlaceholders: false });
  const meshMap = (mgr as unknown as { meshMap: Map<string, THREE.Mesh> }).meshMap;
  return { mgr, meshMap, ids: els.map((e) => e.id) };
}

describe('ElementManager.apply4dStates', () => {
  it('shares one material per (base material, state) instead of cloning per element', () => {
    const { mgr, meshMap, ids } = setup(300);
    const states = new Uint8Array(300).map((_, i) => (i % 3) + 1);
    const base2 = meshMap.get('el-2')!.material;
    mgr.apply4dStates(ids, states, null, STYLE);
    const distinct = new Set<THREE.Material>();
    for (const m of meshMap.values()) distinct.add(m.material as THREE.Material);
    const bases = new Set(
      [...meshMap.values()].map((m) => ((m.userData.originalMaterial ?? m.material) as THREE.Material).uuid),
    );
    // completed keeps the base; not-started and in-progress add at most one variant each per base.
    expect(distinct.size).toBeLessThanOrEqual(bases.size * 3);
    const ns = meshMap.get('el-0')!.material as THREE.MeshStandardMaterial;
    expect(ns.color.getHexString()).toBe('9ca3af');
    expect(ns.opacity).toBeCloseTo(0.2);
    expect(ns.transparent).toBe(true);
    expect((meshMap.get('el-1')!.material as THREE.MeshStandardMaterial).color.getHexString()).toBe('f59e0b');
    expect(meshMap.get('el-2')!.material).toBe(base2);
  });

  it('repaints only the given rows and restores the base material when a row completes', () => {
    const { mgr, meshMap, ids } = setup(10);
    const states = new Uint8Array(10).fill(2);
    mgr.apply4dStates(ids, states, null, STYLE);
    const untouched = meshMap.get('el-5')!.material;
    states[3] = 3;
    states[5] = 3; // changed in the array but not listed: must not be repainted
    mgr.apply4dStates(ids, states, [3], STYLE);
    expect(meshMap.get('el-3')!.material).toBe(meshMap.get('el-3')!.userData.originalMaterial);
    expect(meshMap.get('el-5')!.material).toBe(untouched);
  });

  it('tints batched instances (big models) and clears the tint on reset', () => {
    const { mgr, meshMap, ids } = setup(4);
    const mesh = meshMap.get('el-1')!;
    const batched = new THREE.BatchedMesh(4, 100, 100, new THREE.MeshStandardMaterial());
    const inst = batched.addInstance(batched.addGeometry(mesh.geometry));
    mesh.userData.batchHandle = { batched, instanceId: inst };
    const epoch = mgr.colorEpoch;
    mgr.apply4dStates(ids, Uint8Array.from([0, 2, 0, 0]), null, STYLE);
    const c = new THREE.Color();
    batched.getColorAt(inst, c);
    expect(c.getHexString()).toBe('f59e0b');
    mgr.resetColors();
    batched.getColorAt(inst, c);
    expect(c.getHexString()).toBe('ffffff');
    expect(mgr.colorEpoch).toBeGreaterThan(epoch);
  });
  it('highlight() drops the 4D tint and bumps the epoch; paintHighlight() keeps both intact', () => {
    const { mgr, meshMap, ids } = setup(4);
    mgr.apply4dStates(ids, new Uint8Array(4).fill(2), null, STYLE);
    const epoch = mgr.colorEpoch;
    mgr.paintHighlight(['el-1'], 0xff3b30);
    expect(mgr.colorEpoch).toBe(epoch);
    expect((meshMap.get('el-0')!.material as THREE.MeshStandardMaterial).color.getHexString()).toBe('f59e0b');
    expect((meshMap.get('el-1')!.material as THREE.MeshStandardMaterial).color.getHexString()).toBe('ff3b30');
    mgr.highlight(['el-1'], 0xff3b30);
    expect(mgr.colorEpoch).toBeGreaterThan(epoch);
  });
});

describe('ElementManager 4D highlight overlay', () => {
  it('keeps the highlight on top of the 4D tint across full and partial passes, and drops it when cleared', () => {
    const { mgr, meshMap, ids } = setup(6);
    const states = new Uint8Array(6).fill(1);
    mgr.setFourDOverlay(['el-2'], 0xff3b30);
    mgr.apply4dStates(ids, states, null, STYLE);
    const hex = (id: string) => (meshMap.get(id)!.material as THREE.MeshStandardMaterial).color.getHexString();
    expect(hex('el-2')).toBe('ff3b30');
    expect(hex('el-1')).toBe('9ca3af');
    states[2] = 2;
    mgr.apply4dStates(ids, states, [2], STYLE);
    expect(hex('el-2')).toBe('ff3b30');
    mgr.resetColors();
    mgr.setFourDOverlay(null);
    mgr.apply4dStates(ids, states, null, STYLE);
    expect(hex('el-2')).toBe('f59e0b');
  });
});
