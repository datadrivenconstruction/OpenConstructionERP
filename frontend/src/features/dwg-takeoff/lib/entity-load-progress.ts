/** Progress of loading a converted drawing into the viewer. */
export interface EntityLoadProgress {
  /** `download` while bytes arrive, `parse` while the browser reads them. */
  phase: 'download' | 'parse';
  loaded: number;
  /** Bytes expected, or 0 when the server did not say (compressed responses). */
  total: number;
}

/** Read a response body as text, reporting bytes received as they arrive. */
export async function readTextWithProgress(
  res: Response,
  onBytes: (loaded: number, total: number) => void,
): Promise<string> {
  const total = Number(res.headers.get('content-length')) || 0;
  const reader = res.body!.getReader();
  const decoder = new TextDecoder();
  let loaded = 0;
  let text = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    loaded += value.byteLength;
    text += decoder.decode(value, { stream: true });
    onBytes(loaded, total);
  }
  return text + decoder.decode();
}

/** Whole percent of the download, or null when the total is unknown. */
export function downloadPercent(p: EntityLoadProgress): number | null {
  if (p.phase !== 'download' || p.total <= 0) return null;
  return Math.max(0, Math.min(100, Math.round((p.loaded / p.total) * 100)));
}
