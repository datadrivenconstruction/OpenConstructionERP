import { describe, expect, it } from 'vitest';

import {
  actionableUpdates,
  buildWorkspaceLink,
  cameraStateFromBcf,
  clashCentroidToScene,
  clashMarkers,
  compositionForContext,
  compositionFromVersion,
  contextMatchesLive,
  describeContext,
  issueMarkers,
  parseWorkspaceLink,
  planRestore,
  updateLabel,
  type FederationContext,
  type FederationMemberUpdate,
} from '../federationWorkspace';
import type { FederationMemberLite } from '../useFederatedGeometryLoader';

const member = (id: string, extra: Partial<FederationMemberLite> = {}): FederationMemberLite => ({
  id: `m-${id}`,
  federation_id: 'fed',
  bim_model_id: id,
  discipline: 'arch',
  visible: true,
  z_order: 0,
  color_hint: null,
  ...extra,
});

const ctx = (...ids: string[]): FederationContext => ({
  federation_id: 'fed',
  federation_name: 'Coordination',
  federation_version: 3,
  captured_at: '2026-12-01T00:00:00Z',
  models: ids.map((id) => ({
    model_id: id,
    model_name: `Model ${id}`,
    model_version: '2',
    discipline: 'mep',
    cde_revision_id: null,
    cde_revision_code: 'C02',
  })),
});

describe('deep links', () => {
  it('round-trips topic, clash and version', () => {
    const url = buildWorkspaceLink('f 1', { topic: 'g-1', clashRun: 'r', clashResult: 'x', version: 4 });
    expect(url.startsWith('/bim/federations/f%201?')).toBe(true);
    const parsed = parseWorkspaceLink(new URLSearchParams(url.split('?')[1]));
    expect(parsed).toEqual({ topic: 'g-1', clashRun: 'r', clashResult: 'x', version: 4 });
  });

  it('is a bare path without params and ignores a bad version', () => {
    expect(buildWorkspaceLink('f')).toBe('/bim/federations/f');
    expect(parseWorkspaceLink(new URLSearchParams('version=abc')).version).toBeNull();
    expect(parseWorkspaceLink(new URLSearchParams('version=-2')).version).toBeNull();
  });

  it('omits the result when there is no run', () => {
    expect(buildWorkspaceLink('f', { clashResult: 'x' })).toBe('/bim/federations/f');
  });
});

describe('restoring an issue into the scene', () => {
  it('is live when every recorded model is still a member', () => {
    const plan = planRestore(ctx('a', 'b'), [member('a'), member('b'), member('c')]);
    expect(plan.mode).toBe('live');
    expect(plan.replacedModelIds).toEqual(['c']);
  });

  it('is historic when a recorded model was switched away', () => {
    const plan = planRestore(ctx('a', 'old'), [member('a'), member('new')]);
    expect(plan.mode).toBe('historic');
    expect(plan.missingModelIds).toEqual(['old']);
    expect(plan.replacedModelIds).toEqual(['new']);
  });

  it('builds the composition: keeps saved looks, synthesises gone models', () => {
    const live = [member('a', { color_hint: '#112233', opacity: 0.5, visible: false })];
    const rows = compositionForContext(ctx('a', 'old'), live);
    expect(rows.map((r) => r.bim_model_id)).toEqual(['a', 'old']);
    expect(rows[0]).toMatchObject({ color_hint: '#112233', opacity: 0.5, visible: true });
    expect(rows[1]).toMatchObject({ discipline: 'mep', visible: true, opacity: 1 });
  });

  it('describes the versions an issue saw and matches live visibility', () => {
    expect(describeContext(ctx('a'))).toBe('Model a v2 (C02)');
    expect(describeContext(null)).toBe('');
    expect(contextMatchesLive(ctx('a', 'b'), [member('b'), member('a')])).toBe(true);
    expect(contextMatchesLive(ctx('a'), [member('a'), member('b')])).toBe(false);
    expect(contextMatchesLive(ctx('a'), [member('a'), member('b', { visible: false })])).toBe(true);
    expect(contextMatchesLive(null, [])).toBe(true);
  });

  it('turns a saved version into loader rows with defaults', () => {
    const rows = compositionFromVersion('fed', {
      members: [
        { bim_model_id: 'a', discipline: 'struct', opacity: 0.3, color_hint: '#fff000' },
        { bim_model_id: 'b', visible: false },
      ],
    });
    expect(rows[0]).toMatchObject({ bim_model_id: 'a', opacity: 0.3, color_hint: '#fff000', visible: true });
    expect(rows[1]).toMatchObject({ bim_model_id: 'b', visible: false, discipline: 'other', opacity: 1 });
    expect(compositionFromVersion('fed', null)).toEqual([]);
  });
});

describe('frames and cameras', () => {
  it('maps a Z-up clash centroid into the Y-up scene plus the shared offset', () => {
    expect(clashCentroidToScene({ x: 1, y: 2, z: 3 }, null)).toEqual({ x: 1, y: 3, z: -2 });
    expect(clashCentroidToScene({ x: 1, y: 2, z: 3 }, { x: 10, y: 20, z: 30 })).toEqual({ x: 11, y: 23, z: 28 });
  });

  it('projects the camera target onto the content when it lies ahead', () => {
    const cam = {
      camera_view_point: { x: 0, y: 0, z: 0 },
      camera_direction: { x: 0, y: 0, z: -2 },
      camera_up_vector: { x: 0, y: 1, z: 0 },
      field_of_view: 50,
    };
    const state = cameraStateFromBcf(cam, { x: 0, y: 0, z: -20 })!;
    expect(state.target.z).toBeCloseTo(-20);
    expect(state.fov).toBe(50);
    // content behind the camera: fall back to a fixed distance in front
    expect(cameraStateFromBcf(cam, { x: 0, y: 0, z: 20 })!.target.z).toBeCloseTo(-10);
    expect(cameraStateFromBcf({ ...cam, camera_direction: { x: 0, y: 0, z: 0 } }, null)).toBeNull();
    expect(cameraStateFromBcf(null, null)).toBeNull();
  });
});

describe('markers', () => {
  it('builds clash pins in scene space and skips non-finite centroids', () => {
    const pins = clashMarkers(
      [
        { id: 'r1', cx: 1, cy: 2, cz: 3 },
        { id: 'r2', cx: Number.NaN, cy: 0, cz: 0 },
      ],
      null,
      'r1',
    );
    expect(pins).toHaveLength(1);
    expect(pins[0]).toMatchObject({ id: 'clash:r1', kind: 'clash', selected: true, point: { x: 1, y: 3, z: -2 } });
  });

  it('shows only issues raised in this federation, at the aimed point', () => {
    const cam = {
      camera_view_point: { x: 0, y: 0, z: 0 },
      camera_direction: { x: 1, y: 0, z: 0 },
      camera_up_vector: { x: 0, y: 1, z: 0 },
    };
    const pins = issueMarkers(
      [
        { guid: 'g1', camera: cam, federationId: 'fed' },
        { guid: 'g2', camera: cam, federationId: 'other' },
        { guid: 'g3', camera: null, federationId: 'fed' },
      ],
      'fed',
      { x: 5, y: 0, z: 0 },
      'g1',
    );
    expect(pins.map((p) => p.id)).toEqual(['issue:g1']);
    expect(pins[0]?.point.x).toBeCloseTo(5);
    expect(pins[0]?.selected).toBe(true);
  });
});

describe('update notices', () => {
  const upd = (over: Partial<FederationMemberUpdate>): FederationMemberUpdate => ({
    member_id: 'm',
    current_model_id: 'a',
    current_model_name: 'MEP',
    current_version: '1',
    target_model_id: 'b',
    target_version: '2',
    cde_container_id: null,
    cde_revision_id: null,
    cde_revision_code: null,
    source: 'model_chain',
    pin_mode: 'pinned',
    auto: false,
    ...over,
  });

  it('only counts updates with a model to switch to', () => {
    const list = [upd({}), upd({ target_model_id: null, target_version: null, cde_revision_code: 'C03' })];
    expect(actionableUpdates(list)).toHaveLength(1);
  });

  it('labels a model upgrade and a revision-only notice', () => {
    expect(updateLabel(upd({}))).toBe('MEP v1 to v2');
    expect(updateLabel(upd({ target_model_id: null, target_version: null, cde_revision_code: 'C03' }))).toBe('MEP C03');
  });
});
