// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Pure helpers for the 360-degree panorama viewer.
 *
 * The daily-diary photo gallery flags equirectangular captures with the
 * ``is_360`` boolean (already exposed by the backend DiaryPhotoResponse).
 * These helpers decide when the spherical viewer applies and which URL to
 * texture the sphere with - kept free of three.js / React so they can be
 * unit-tested in isolation (no WebGL, no DOM).
 */

/** The shape this module needs from a diary photo - a structural subset of
 * the full ``DiaryPhoto`` type so the helpers stay decoupled from the API. */
export interface Panorama360Photo {
  is_360?: boolean | null;
  file_url?: string | null;
  thumbnail_url?: string | null;
}

/**
 * True when a photo should offer the spherical 360 viewer.
 *
 * A photo qualifies only when it is explicitly flagged ``is_360`` AND has a
 * usable full-resolution ``file_url`` to texture the sphere with. The
 * thumbnail is deliberately NOT enough on its own: a low-res thumb wrapped on
 * a sphere looks broken, and a flag with no source URL cannot be rendered.
 */
export function is360Photo(photo: Panorama360Photo | null | undefined): boolean {
  if (!photo) return false;
  if (photo.is_360 !== true) return false;
  const url = photo.file_url;
  return typeof url === 'string' && url.trim().length > 0;
}

/**
 * The URL to texture the equirectangular sphere with.
 *
 * Always the full-resolution ``file_url`` - the sphere wraps the whole image,
 * so a thumbnail would look pixelated. Returns ``null`` when there is no
 * usable source (the caller then keeps the flat thumbnail and skips the
 * viewer). Reuses the already-served photo URL; no new endpoint.
 */
export function panoramaImageUrl(
  photo: Panorama360Photo | null | undefined,
): string | null {
  if (!photo) return null;
  const url = photo.file_url;
  if (typeof url !== 'string') return null;
  const trimmed = url.trim();
  return trimmed.length > 0 ? trimmed : null;
}

// ── View geometry ────────────────────────────────────────────────────────
// Yaw is degrees from the image centre, positive to the right (-180..180);
// pitch is degrees above the horizon. A sheet bearing is degrees clockwise from
// sheet up, and a capture heading is the bearing the image centre faces.

/** A view direction inside a panorama. */
export interface PanoramaView {
  yaw: number;
  pitch: number;
  fov?: number;
}

/** Wrap an angle to ``-180..180``. */
export function wrapYaw(deg: number): number {
  const r = (((deg + 180) % 360) + 360) % 360;
  return r - 180;
}

/** Unit direction on the viewer sphere for a yaw and pitch (image centre is -X). */
export function viewToDirection(yaw: number, pitch: number): [number, number, number] {
  const y = (yaw * Math.PI) / 180;
  const p = (pitch * Math.PI) / 180;
  return [-Math.cos(y) * Math.cos(p), Math.sin(p), -Math.sin(y) * Math.cos(p)];
}

/** Inverse of {@link viewToDirection}; the direction need not be normalised. */
export function directionToView(x: number, y: number, z: number): PanoramaView {
  const len = Math.hypot(x, y, z) || 1;
  return {
    yaw: wrapYaw((Math.atan2(-z, -x) * 180) / Math.PI),
    pitch: (Math.asin(Math.max(-1, Math.min(1, y / len))) * 180) / Math.PI,
  };
}

/** Bearing between two sheet points (x right, y down), degrees clockwise from sheet up. */
export function sheetBearing(x1: number, y1: number, x2: number, y2: number): number {
  const deg = (Math.atan2(x2 - x1, -(y2 - y1)) * 180) / Math.PI;
  return ((deg % 360) + 360) % 360;
}

/** Yaw that looks along a sheet bearing from a capture with this heading. */
export function yawForBearing(bearing: number, heading: number | null | undefined): number {
  return wrapYaw(bearing - (heading ?? 0));
}

/** Sheet bearing of a yaw; ``null`` when the capture heading is unknown. */
export function bearingForYaw(yaw: number, heading: number | null | undefined): number | null {
  if (heading == null) return null;
  return (((heading + yaw) % 360) + 360) % 360;
}
