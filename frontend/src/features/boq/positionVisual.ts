// Pure logic behind group images and the 3D snapshot of BOQ lines (issue #601):
// group image inheritance, the geometry sources linked to a line or section, and
// the camera that frames them. No React, DOM or Three.js here, so it tests in node.

export interface VisualRow {
  id: string;
  parent_id?: string | null;
  unit?: string | null;
  quantity?: number | string | null;
  unit_rate?: number | string | null;
  image_document_id?: string | null;
  cad_element_ids?: unknown;
  cad_model_id?: string | null;
  metadata?: Record<string, unknown> | null;
  updated_at?: string | null;
}

const SECTION_UNITS = new Set(['', 'section']);

/** Same rule as the backend: a header unit and zero quantity and rate. */
export function isSectionRow(row: VisualRow): boolean {
  const unit = String(row.unit ?? '').trim().toLowerCase();
  return SECTION_UNITS.has(unit) && Number(row.quantity ?? 0) === 0 && Number(row.unit_rate ?? 0) === 0;
}

/** Line id -> image of its nearest ancestor section, for lines without their own image. */
export function groupImageMap(rows: readonly VisualRow[]): Map<string, string> {
  const byId = new Map(rows.map((r) => [r.id, r]));
  const out = new Map<string, string>();
  for (const row of rows) {
    if (row.image_document_id || isSectionRow(row)) continue;
    const seen = new Set<string>();
    let parent = row.parent_id ? byId.get(row.parent_id) : undefined;
    while (parent && !seen.has(parent.id)) {
      seen.add(parent.id);
      if (parent.image_document_id && isSectionRow(parent)) {
        out.set(row.id, parent.image_document_id);
        break;
      }
      parent = parent.parent_id ? byId.get(parent.parent_id) : undefined;
    }
  }
  return out;
}

export type DisplayedImage = { docId: string; inherited: boolean } | null;

export function displayedImage(
  own: string | null | undefined,
  inheritedId: string | null | undefined,
  showGroup: boolean,
): DisplayedImage {
  if (own) return { docId: own, inherited: false };
  if (showGroup && inheritedId) return { docId: inheritedId, inherited: true };
  return null;
}

// ── geometry sources ──────────────────────────────────────────────────────

export type VisualSourceKind = 'bim' | 'design';

export interface VisualSource {
  kind: VisualSourceKind;
  modelId: string;
  /** Design revision the lines came from, when the design adapter recorded it. */
  revisionId: string | null;
  elementIds: string[];
  /** Newest change among the contributing lines (ISO string, '' when unknown). */
  updatedAt: string;
}

/** Element count above which a snapshot shows only the first ones (GPU and upload time). */
export const MAX_SNAPSHOT_ELEMENTS = 2000;

function idsOf(row: VisualRow): string[] {
  const raw = row.cad_element_ids;
  return Array.isArray(raw) ? raw.filter((x): x is string => typeof x === 'string' && x.length > 0) : [];
}

/** Design-produced lines carry ``metadata.provenance.source === 'design'`` (design source adapter). */
export function sourceKindOf(row: VisualRow): { kind: VisualSourceKind; revisionId: string | null } {
  const prov = (row.metadata as { provenance?: Record<string, unknown> } | null | undefined)?.provenance;
  if (prov && prov.source === 'design') {
    const rev = prov.design_revision_id ?? prov.revision_id;
    return { kind: 'design', revisionId: typeof rev === 'string' && rev ? rev : null };
  }
  return { kind: 'bim', revisionId: null };
}

/** The row and, for a section, every row below it. */
export function subtreeOf(rows: readonly VisualRow[], rootId: string): VisualRow[] {
  const kids = new Map<string, VisualRow[]>();
  for (const r of rows) {
    if (!r.parent_id) continue;
    const list = kids.get(r.parent_id);
    if (list) list.push(r);
    else kids.set(r.parent_id, [r]);
  }
  const root = rows.find((r) => r.id === rootId);
  if (!root) return [];
  const seen = new Set<string>();
  const stack = [root];
  while (stack.length) {
    const r = stack.pop()!;
    if (seen.has(r.id)) continue;
    seen.add(r.id);
    stack.push(...(kids.get(r.id) ?? []));
  }
  return rows.filter((r) => seen.has(r.id));
}

/**
 * Geometry linked to a line or section, one entry per (source, model), newest first.
 * ``fallbackModelId`` stands in for rows linked before lines recorded their model.
 */
export function resolveVisualSources(
  rows: readonly VisualRow[],
  targetId: string,
  fallbackModelId: string | null | undefined,
): VisualSource[] {
  const groups = new Map<string, VisualSource & { seen: Set<string> }>();
  for (const row of subtreeOf(rows, targetId)) {
    const ids = idsOf(row);
    const modelId = row.cad_model_id || fallbackModelId || null;
    if (!ids.length || !modelId) continue;
    const { kind, revisionId } = sourceKindOf(row);
    const key = `${kind}:${modelId}`;
    let g = groups.get(key);
    if (!g) {
      g = { kind, modelId, revisionId, elementIds: [], updatedAt: '', seen: new Set() };
      groups.set(key, g);
    }
    for (const id of ids) {
      if (!g.seen.has(id)) {
        g.seen.add(id);
        g.elementIds.push(id);
      }
    }
    const at = row.updated_at ?? '';
    if (at > g.updatedAt) g.updatedAt = at;
    if (!g.revisionId && revisionId) g.revisionId = revisionId;
  }
  return [...groups.values()]
    .map(({ seen: _seen, ...g }) => g)
    .sort((a, b) => (a.updatedAt === b.updatedAt ? 0 : a.updatedAt > b.updatedAt ? -1 : 1));
}

export function capElements(ids: readonly string[], max = MAX_SNAPSHOT_ELEMENTS): { ids: string[]; truncated: number } {
  return ids.length > max ? { ids: ids.slice(0, max), truncated: ids.length - max } : { ids: [...ids], truncated: 0 };
}

// ── camera ────────────────────────────────────────────────────────────────

export type Vec3 = [number, number, number];
export type SnapshotView = 'iso' | 'front' | 'top';
export type UpAxis = 'y' | 'z';

export interface CameraFit {
  position: Vec3;
  target: Vec3;
  up: Vec3;
  near: number;
  far: number;
}

/** Unit view direction (from target towards camera) in a Y-up or Z-up world. */
export function viewDirection(view: SnapshotView, up: UpAxis): Vec3 {
  // Expressed as (right, back, up) and then mapped onto the world axes.
  const local: Vec3 = view === 'top' ? [0, -0.0001, 1] : view === 'front' ? [0, -1, 0] : [1, -1, 0.8165];
  const len = Math.hypot(...local);
  const [r, b, u] = local.map((v) => v / len) as Vec3;
  return up === 'z' ? [r, b, u] : [r, u, -b];
}

/**
 * Camera that frames the box ``min..max`` from ``view``: the bounding sphere fills the
 * narrower of the two fields of view with ``margin`` to spare.
 */
export function fitCamera(
  min: Vec3,
  max: Vec3,
  opts: { view: SnapshotView; up: UpAxis; fovDeg: number; aspect: number; margin?: number },
): CameraFit | null {
  if (![...min, ...max].every(Number.isFinite) || min.some((v, i) => v > max[i]!)) return null;
  const target: Vec3 = [(min[0] + max[0]) / 2, (min[1] + max[1]) / 2, (min[2] + max[2]) / 2];
  const radius = Math.max(Math.hypot(max[0] - min[0], max[1] - min[1], max[2] - min[2]) / 2, 1e-3);
  const vFov = (opts.fovDeg * Math.PI) / 180;
  const hFov = 2 * Math.atan(Math.tan(vFov / 2) * Math.max(opts.aspect, 1e-3));
  const half = Math.min(vFov, hFov) / 2;
  const dist = (radius * (opts.margin ?? 1.1)) / Math.sin(half);
  const d = viewDirection(opts.view, opts.up);
  return {
    position: [target[0] + d[0] * dist, target[1] + d[1] * dist, target[2] + d[2] * dist],
    target,
    up: opts.up === 'z' ? [0, 0, 1] : [0, 1, 0],
    near: Math.max(dist - radius * 2, dist / 1000),
    far: dist + radius * 2,
  };
}

/** Output size with the longest side ``maxSide``, keeping the aspect of ``w x h``. */
export function snapshotSize(w: number, h: number, maxSide = 1600): { width: number; height: number } {
  if (!(w > 0) || !(h > 0)) return { width: maxSide, height: Math.round((maxSide * 3) / 4) };
  const s = maxSide / Math.max(w, h);
  return { width: Math.max(1, Math.round(w * s)), height: Math.max(1, Math.round(h * s)) };
}
