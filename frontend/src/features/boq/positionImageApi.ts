// One representative image per commercial BOQ position.
import { apiDelete, apiPut, fetchWithAuth, getErrorMessage } from '@/shared/lib/api';
import type { Position } from './api';

export const POSITION_IMAGE_MIME = ['image/jpeg', 'image/png', 'image/webp'] as const;
export const POSITION_IMAGE_MAX_BYTES = 5 * 1024 * 1024;
export const POSITION_IMAGE_MAX_SIDE = 8000;

export type PositionImageProblem = 'type' | 'size' | 'dimensions';

/** Fast client-side feedback; the server stays authoritative. */
export function validatePositionImage(file: { type: string; size: number }): PositionImageProblem | null {
  if (!(POSITION_IMAGE_MIME as readonly string[]).includes(file.type)) return 'type';
  if (file.size > POSITION_IMAGE_MAX_BYTES) return 'size';
  return null;
}

export function exceedsImageSide(width: number, height: number): boolean {
  return width > POSITION_IMAGE_MAX_SIDE || height > POSITION_IMAGE_MAX_SIDE;
}

/** Reads the pixel size in the browser; null when the file cannot be decoded. */
export async function readImageSize(file: Blob): Promise<{ width: number; height: number } | null> {
  if (typeof createImageBitmap !== 'function') return null;
  try {
    const bmp = await createImageBitmap(file);
    const size = { width: bmp.width, height: bmp.height };
    bmp.close?.();
    return size;
  } catch {
    return null;
  }
}

export type ImageSize = 'thumbnail' | 'original';

/** Keyed by document id, so a replaced image is a new URL and a new cache entry. */
export function imageUrl(documentId: string, size: ImageSize): string {
  return `/api/v1/boq/images/${encodeURIComponent(documentId)}/?size=${size}`;
}

const base = (positionId: string) => `/api/v1/boq/positions/${encodeURIComponent(positionId)}/image/`;
const versionQuery = (version?: number | null) => (version == null ? '' : `?version=${version}`);

async function failure(res: Response): Promise<Error> {
  let detail: unknown = null;
  try {
    detail = (await res.json())?.detail;
  } catch {
    /* not JSON */
  }
  return new Error(typeof detail === 'string' && detail ? detail : `HTTP ${res.status}`);
}

export async function uploadPositionImage(positionId: string, file: File, version?: number | null): Promise<Position> {
  const form = new FormData();
  form.append('file', file);
  const res = await fetchWithAuth(`${base(positionId)}${versionQuery(version)}`, { method: 'POST', body: form });
  if (!res.ok) throw await failure(res);
  return (await res.json()) as Position;
}

export function assignPositionImage(positionId: string, imageDocumentId: string, version?: number | null): Promise<Position> {
  return apiPut<Position>(`/v1/boq/positions/${encodeURIComponent(positionId)}/image/`, {
    image_document_id: imageDocumentId,
    ...(version == null ? {} : { version }),
  });
}

export function removePositionImage(positionId: string, version?: number | null): Promise<Position> {
  return apiDelete<Position>(`/v1/boq/positions/${encodeURIComponent(positionId)}/image/${versionQuery(version)}`);
}

export async function uploadBoqImage(
  boqId: string,
  file: File,
): Promise<{ image_document_id: string; mime_type: string; width: number; height: number; size: number }> {
  const form = new FormData();
  form.append('file', file);
  const res = await fetchWithAuth(`/api/v1/boq/boqs/${encodeURIComponent(boqId)}/images/`, { method: 'POST', body: form });
  if (!res.ok) throw await failure(res);
  return res.json();
}

export const imageErrorText = (err: unknown): string => getErrorMessage(err);
