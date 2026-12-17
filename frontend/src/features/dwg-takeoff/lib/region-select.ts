// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Chat area selection on a drawing: client-px gesture to world units, and what lies inside. */
import { pointInPolygon } from '@/features/erp-chat/DocumentChat/useChatRegionStore';
import { screenToWorld, type ViewportState } from './viewport';

type Pt = { x: number; y: number };

/** Client-px gesture points to DXF world units (Y up) through the canvas rect and the viewport. */
export function clientPolygonToWorld(points: Pt[], rect: { left: number; top: number }, vp: ViewportState): Pt[] {
  return points.map((p) => screenToWorld(p.x - rect.left, p.y - rect.top, vp));
}

interface Located {
  id: string;
  layer: string;
  start?: Pt;
  end?: Pt;
  vertices?: Pt[];
}

/** Entities that are shown (layer on, not hidden) with at least one vertex, start or end inside the outline. */
export function countEntitiesInRegion(
  entities: readonly Located[],
  visibleLayers: ReadonlySet<string>,
  hiddenIds: ReadonlySet<string>,
  outline: Pt[],
): number {
  let n = 0;
  for (const e of entities) {
    if (!visibleLayers.has(e.layer) || hiddenIds.has(e.id)) continue;
    const pts = [e.start, e.end, ...(e.vertices ?? [])];
    if (pts.some((p) => p && pointInPolygon(p, outline))) n += 1;
  }
  return n;
}
