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

  function batchedSetup() {
    const ctx = setup(4);
    const mesh = ctx.meshMap.get('el-1')!;
    const batched = new THREE.BatchedMesh(4, 100, 100, new THREE.MeshStandardMaterial());
    const inst = batched.addInstance(batched.addGeometry(mesh.geometry));
    mesh.userData.batchHandle = { batched, instanceId: inst };
    return { ...ctx, batched, inst };
  }
  const hex = (b: THREE.BatchedMesh, i: number) => {
    const c = new THREE.Color();
    b.getColorAt(i, c);
    return c.getHexString();
  };

  it('hides not-started batched instances and restores them on every other state', () => {
    const { mgr, ids, batched, inst } = batchedSetup();
    mgr.apply4dStates(ids, Uint8Array.from([0, 1, 0, 0]), null, STYLE);
    expect(batched.getVisibleAt(inst)).toBe(false);
    expect(hex(batched, inst)).toBe('ffffff');
    for (const state of [2, 3, 0]) {
      mgr.apply4dStates(ids, Uint8Array.from([0, 1, 0, 0]), [1], STYLE);
      expect(batched.getVisibleAt(inst)).toBe(false);
      mgr.apply4dStates(ids, Uint8Array.from([0, state, 0, 0]), [1], STYLE);
      expect(batched.getVisibleAt(inst)).toBe(true);
      expect(hex(batched, inst)).toBe(state === 2 ? 'f59e0b' : 'ffffff');
    }
  });

  it('does not unhide a batched instance the user hid, and resetColors restores ours', () => {
    const { mgr, ids, batched, inst } = batchedSetup();
    batched.setVisibleAt(inst, false);
    mgr.apply4dStates(ids, Uint8Array.from([0, 1, 0, 0]), null, STYLE);
    mgr.apply4dStates(ids, Uint8Array.from([0, 3, 0, 0]), [1], STYLE);
    expect(batched.getVisibleAt(inst)).toBe(false);
    batched.setVisibleAt(inst, true);
    mgr.apply4dStates(ids, Uint8Array.from([0, 1, 0, 0]), [1], STYLE);
    expect(batched.getVisibleAt(inst)).toBe(false);
    mgr.resetColors();
    expect(batched.getVisibleAt(inst)).toBe(true);
  });

  it('keeps a category opacity material when the 4D state changes and restores it on completion', () => {
    const { mgr, meshMap, ids } = setup(4);
    mgr.apply4dStates(ids, Uint8Array.from([0, 2, 0, 0]), null, STYLE);
    const mesh = meshMap.get('el-1')!;
    mgr.setCategoryOpacity('Walls', 0.4);
    const category = mesh.material as THREE.MeshStandardMaterial;
    expect(category.opacity).toBeCloseTo(0.4);
    mgr.apply4dStates(ids, Uint8Array.from([0, 3, 0, 0]), [1], STYLE);
    expect(mesh.material).toBe(category);
    mgr.apply4dStates(ids, Uint8Array.from([0, 2, 0, 0]), [1], STYLE);
    mgr.apply4dStates(ids, Uint8Array.from([0, 0, 0, 0]), [1], STYLE);
    expect(mesh.material).toBe(category);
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
  it('highlight leaves no mesh holding a disposed 4D variant and clears the variant cache', () => {
    const { mgr, meshMap, ids } = setup(6);
    mgr.apply4dStates(ids, new Uint8Array(6).fill(2), null, STYLE);
    const variant = meshMap.get('el-3')!.material as THREE.Material;
    const dispose = vi.spyOn(variant, 'dispose');
    mgr.highlight(['el-0']);
    expect(dispose).toHaveBeenCalled();
    expect(meshMap.get('el-3')!.material).not.toBe(variant);
    expect((mgr as unknown as { fourDVariants: Map<string, unknown> }).fourDVariants.size).toBe(0);
  });
  it('clear() bumps colorEpoch and drops 4D variants and tinted batches of the old model', () => {
    const { mgr, ids, batched } = batchedSetup();
    mgr.apply4dStates(ids, Uint8Array.from([2, 2, 2, 2]), null, STYLE);
    const internals = mgr as unknown as {
      fourDVariants: Map<string, unknown>;
      tintedBatches: Set<unknown>;
    };
    expect(internals.fourDVariants.size).toBeGreaterThan(0);
    const epoch = mgr.colorEpoch;
    const setColorAt = vi.spyOn(batched, 'setColorAt');
    mgr.clear();
    expect(mgr.colorEpoch).toBeGreaterThan(epoch);
    expect(internals.fourDVariants.size).toBe(0);
    expect(internals.tintedBatches.size).toBe(0);
    mgr.resetColors();
    expect(setColorAt).not.toHaveBeenCalled();
  });

  it('bumps colorEpoch when new meshes appear so a late mesh gets a full repaint', () => {
    const { mgr } = setup(2);
    const epoch = mgr.colorEpoch;
    mgr.loadElements(
      [{ id: 'late', name: 'L', element_type: 'Walls', discipline: 'architectural',
         bounding_box: { min_x: 0, min_y: 0, min_z: 0, max_x: 1, max_y: 1, max_z: 1 } }],
      { skipPlaceholders: false },
    );
    expect(mgr.colorEpoch).toBeGreaterThan(epoch);
  });

  it('does not clobber a selection/hover overlay; the 4D look lands on restore', () => {
    const { mgr, meshMap, ids } = setup(4);
    const mesh = meshMap.get('el-1')!;
    const base = mesh.material;
    const overlay = new THREE.MeshStandardMaterial({ color: 0xff00ff });
    mesh.userData.overlayBase = base;
    mesh.material = overlay;
    mgr.apply4dStates(ids, Uint8Array.from([0, 2, 0, 0]), null, STYLE);
    expect(mesh.material).toBe(overlay);
    const inProgress = mesh.userData.overlayBase as THREE.MeshStandardMaterial;
    expect(inProgress.color.getHexString()).toBe('f59e0b');
    mgr.apply4dStates(ids, Uint8Array.from([0, 3, 0, 0]), [1], STYLE);
    expect(mesh.material).toBe(overlay);
    expect(mesh.userData.overlayBase).toBe(base);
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
