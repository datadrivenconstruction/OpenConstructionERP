// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Pure logic of the federation coordination workspace: what an issue records,
 * how it is restored into the federated scene, deep links, update notices and
 * the frame conversion for clash pins. No React, no Three.js, so it is cheap
 * to test.
 */

import { fmtList } from '@/shared/lib/formatters';
import type { FederationMemberLite } from './useFederatedGeometryLoader';
import type {
  FederatedCameraState,
  FederatedMarker,
} from './FederatedViewerScene';

/* ── Types mirrored from the backend ──────────────────────────────── */

export interface FederationContextModel {
  model_id: string;
  model_name: string;
  model_version: string | null;
  discipline: string;
  cde_revision_id: string | null;
  cde_revision_code: string | null;
}

/** What was on screen when an issue was raised (stored on the BCF topic). */
export interface FederationContext {
  federation_id: string;
  federation_name: string;
  federation_version: number;
  captured_at: string;
  models: FederationContextModel[];
}

export interface FederationMemberUpdate {
  member_id: string;
  current_model_id: string;
  current_model_name: string;
  current_version: string | null;
  target_model_id: string | null;
  target_version: string | null;
  cde_container_id: string | null;
  cde_revision_id: string | null;
  cde_revision_code: string | null;
  source: 'model_chain' | 'cde_revision';
  pin_mode: string;
  auto: boolean;
}

/* ── Deep links ───────────────────────────────────────────────────── */

export interface WorkspaceLinkParams {
  /** BCF topic guid to open (restores its viewpoint and models). */
  topic?: string | null;
  /** Clash run + result to focus. */
  clashRun?: string | null;
  clashResult?: string | null;
  /** Saved federation version to show instead of the live composition. */
  version?: number | null;
}

export function buildWorkspaceLink(
  federationId: string,
  params: WorkspaceLinkParams = {},
): string {
  const q = new URLSearchParams();
  if (params.topic) q.set('topic', params.topic);
  if (params.clashRun) q.set('clash', params.clashRun);
  if (params.clashRun && params.clashResult) q.set('result', params.clashResult);
  if (params.version != null && Number.isFinite(params.version)) {
    q.set('version', String(params.version));
  }
  const qs = q.toString();
  return `/bim/federations/${encodeURIComponent(federationId)}${qs ? `?${qs}` : ''}`;
}

export function parseWorkspaceLink(search: URLSearchParams): WorkspaceLinkParams {
  const version = Number.parseInt(search.get('version') ?? '', 10);
  return {
    topic: search.get('topic') || null,
    clashRun: search.get('clash') || null,
    clashResult: search.get('result') || null,
    version: Number.isFinite(version) && version > 0 ? version : null,
  };
}

/* ── Restore planning ─────────────────────────────────────────────── */

export interface RestorePlan {
  /** `live`: every model of the issue is still a member, show the live set.
   *  `historic`: the issue saw models the federation no longer holds. */
  mode: 'live' | 'historic';
  /** Models the issue referenced that are not in the live federation. */
  missingModelIds: string[];
  /** Live members now at a different model than the issue recorded. */
  replacedModelIds: string[];
}

/**
 * Compare what an issue recorded with the live federation. A model the issue
 * saw that the federation no longer holds (switched to a newer revision, or
 * removed) forces a historic composition so the viewpoint lands on the
 * geometry it was captured against.
 */
export function planRestore(
  ctx: Pick<FederationContext, 'models'> | null | undefined,
  live: readonly Pick<FederationMemberLite, 'bim_model_id'>[],
): RestorePlan {
  const liveIds = new Set(live.map((m) => m.bim_model_id));
  const missing = (ctx?.models ?? [])
    .map((m) => m.model_id)
    .filter((id) => !liveIds.has(id));
  const recorded = new Set((ctx?.models ?? []).map((m) => m.model_id));
  const replaced = live.map((m) => m.bim_model_id).filter((id) => !recorded.has(id));
  return {
    mode: missing.length === 0 ? 'live' : 'historic',
    missingModelIds: missing,
    replacedModelIds: replaced,
  };
}

/**
 * Members to load for an issue's context. Rows for models the federation still
 * holds keep their saved look; models it no longer holds are synthesised from
 * the context entry so they can be fetched and shown.
 */
export function compositionForContext(
  ctx: Pick<FederationContext, 'federation_id' | 'models'>,
  live: readonly FederationMemberLite[],
): FederationMemberLite[] {
  const byModel = new Map(live.map((m) => [m.bim_model_id, m]));
  return ctx.models.map((c, i) => {
    const existing = byModel.get(c.model_id);
    if (existing) return { ...existing, visible: true };
    return {
      id: `ctx-${c.model_id}`,
      federation_id: ctx.federation_id,
      bim_model_id: c.model_id,
      discipline: c.discipline || 'other',
      visible: true,
      z_order: i,
      color_hint: null,
      opacity: 1,
    };
  });
}

/** Member rows of a saved version's composition, in the loader's shape. */
export function compositionFromVersion(
  federationId: string,
  composition: { members?: Array<Record<string, unknown>> } | null | undefined,
): FederationMemberLite[] {
  return (composition?.members ?? []).map((e, i) => ({
    id: `v-${String(e.bim_model_id)}`,
    federation_id: federationId,
    bim_model_id: String(e.bim_model_id),
    discipline: typeof e.discipline === 'string' ? e.discipline : 'other',
    visible: e.visible !== false,
    z_order: typeof e.z_order === 'number' ? e.z_order : i,
    color_hint: typeof e.color_hint === 'string' ? e.color_hint : null,
    opacity: typeof e.opacity === 'number' ? e.opacity : 1,
    pin_mode: typeof e.pin_mode === 'string' ? e.pin_mode : 'pinned',
    cde_container_id: typeof e.cde_container_id === 'string' ? e.cde_container_id : null,
    cde_revision_id: typeof e.cde_revision_id === 'string' ? e.cde_revision_id : null,
    cde_revision_code: typeof e.cde_revision_code === 'string' ? e.cde_revision_code : null,
  }));
}

/* ── Camera / frames ──────────────────────────────────────────────── */

interface V3 {
  x: number;
  y: number;
  z: number;
}

/**
 * Clash centroids are canonical Z-up; the scene is Y-up (x, z, -y) and each
 * member hangs off the shared origin offset, which moves the geometry the
 * centroid refers to.
 */
export function clashCentroidToScene(c: V3, originOffset: Partial<V3> | null | undefined): V3 {
  return {
    x: c.x + (originOffset?.x ?? 0),
    y: c.z + (originOffset?.y ?? 0),
    z: -c.y + (originOffset?.z ?? 0),
  };
}

interface BcfCameraLike {
  camera_view_point: V3;
  camera_direction: V3;
  camera_up_vector: V3;
  field_of_view?: number;
}

/**
 * Rebuild a scene camera from a stored BCF camera. BCF has no look-at target,
 * so it is projected from the position along the view direction to the middle
 * of the loaded content when that lies ahead, else a fixed distance.
 */
export function cameraStateFromBcf(
  cam: BcfCameraLike | null | undefined,
  contentCentre: V3 | null,
): FederatedCameraState | null {
  if (!cam) return null;
  const p = cam.camera_view_point;
  const d = cam.camera_direction;
  const len = Math.hypot(d.x, d.y, d.z);
  if (!Number.isFinite(len) || len < 1e-9) return null;
  const dir = { x: d.x / len, y: d.y / len, z: d.z / len };
  let dist = 10;
  if (contentCentre) {
    const ahead =
      (contentCentre.x - p.x) * dir.x +
      (contentCentre.y - p.y) * dir.y +
      (contentCentre.z - p.z) * dir.z;
    if (Number.isFinite(ahead) && ahead > 0.5) dist = ahead;
  }
  return {
    position: { x: p.x, y: p.y, z: p.z },
    target: { x: p.x + dir.x * dist, y: p.y + dir.y * dist, z: p.z + dir.z * dist },
    up: { ...cam.camera_up_vector },
    fov: cam.field_of_view && cam.field_of_view > 0 ? cam.field_of_view : 60,
  };
}

/* ── Markers ──────────────────────────────────────────────────────── */

export interface ClashPin {
  id: string;
  cx: number;
  cy: number;
  cz: number;
}

export function clashMarkers(
  rows: readonly ClashPin[],
  originOffset: Partial<V3> | null | undefined,
  selectedId?: string | null,
): FederatedMarker[] {
  return rows
    .filter((r) => [r.cx, r.cy, r.cz].every(Number.isFinite))
    .map((r) => ({
      id: `clash:${r.id}`,
      kind: 'clash' as const,
      point: clashCentroidToScene({ x: r.cx, y: r.cy, z: r.cz }, originOffset),
      selected: selectedId === r.id,
    }));
}

export interface TopicPin {
  guid: string;
  camera: BcfCameraLike | null;
  federationId: string | null;
}

/** Issue pins sit where the viewpoint camera was aimed. */
export function issueMarkers(
  topics: readonly TopicPin[],
  federationId: string,
  contentCentre: V3 | null,
  selectedGuid?: string | null,
): FederatedMarker[] {
  const out: FederatedMarker[] = [];
  for (const t of topics) {
    if (t.federationId !== federationId) continue;
    const cam = cameraStateFromBcf(t.camera, contentCentre);
    if (!cam) continue;
    out.push({
      id: `issue:${t.guid}`,
      kind: 'issue',
      point: cam.target,
      selected: selectedGuid === t.guid,
    });
  }
  return out;
}

/* ── Updates ──────────────────────────────────────────────────────── */

/** Updates the user can act on now (a target model exists). */
export function actionableUpdates(updates: readonly FederationMemberUpdate[]): FederationMemberUpdate[] {
  return updates.filter((u) => u.target_model_id !== null);
}

export function updateLabel(u: FederationMemberUpdate): string {
  const from = u.current_version ? `v${u.current_version}` : '';
  if (!u.target_version) return [u.current_model_name, u.cde_revision_code ?? ''].filter(Boolean).join(' ');
  const to = `v${u.target_version}`;
  return [u.current_model_name, from ? `${from} to ${to}` : to].filter(Boolean).join(' ');
}

/* ── Issue context helpers ────────────────────────────────────────── */

/** One-line description of the versions an issue was raised against. */
export function describeContext(ctx: FederationContext | null | undefined): string {
  if (!ctx || ctx.models.length === 0) return '';
  return fmtList(
    ctx.models.map((m) => `${m.model_name || m.model_id.slice(0, 8)}${m.model_version ? ` v${m.model_version}` : ''}${m.cde_revision_code ? ` (${m.cde_revision_code})` : ''}`),
  );
}

/** True when the issue was captured against exactly the models now loaded. */
export function contextMatchesLive(
  ctx: FederationContext | null | undefined,
  live: readonly Pick<FederationMemberLite, 'bim_model_id' | 'visible'>[],
): boolean {
  if (!ctx) return true;
  const a = ctx.models.map((m) => m.model_id).sort().join(',');
  const b = live.filter((m) => m.visible).map((m) => m.bim_model_id).sort().join(',');
  return a === b;
}
