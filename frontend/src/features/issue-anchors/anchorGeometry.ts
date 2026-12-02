// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Pure helpers kept apart from the viewer components so they load without three.js.
import type { AnchorKind, Vec3 } from './api';

/** Canonical Z-up model point to the viewer's Y-up frame (same rule as the clash focus). */
export function toViewerFrame(p: Vec3): Vec3 {
  return { x: p.x, y: p.z, z: -p.y };
}

/** Normalised device coordinates to pixels inside a `w` x `h` box; null when behind the camera. */
export function ndcToScreen(ndc: Vec3, w: number, h: number): { x: number; y: number } | null {
  if (ndc.z > 1 || ndc.z < -1) return null;
  return { x: ((ndc.x + 1) / 2) * w, y: ((1 - ndc.y) / 2) * h };
}

/** Plan Room route that pins ``kind:id`` on the next sheet click. */
export function attachLink(kind: AnchorKind, id: string, documentId?: string | null): string {
  const params = new URLSearchParams({ attach: `${kind}:${id}` });
  if (documentId) params.set('doc', documentId);
  return `/plan-room?${params.toString()}`;
}
