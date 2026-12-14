// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction

/** Measured upload state: bytes sent, rolling speed and the time left at that speed. */
export interface UploadProgressDetail {
  loaded: number;
  total: number;
  percent: number;
  /** Bytes per second over the last few seconds; null until enough has been sent to tell. */
  speedBps: number | null;
  /** Seconds left at the current speed; null while the speed is unknown. */
  etaS: number | null;
}

const RATE_WINDOW_MS = 4000;
const RATE_MIN_SPAN_MS = 500;

/** Rolling-window speed and ETA from successive `loaded` readings. */
export function createRateTracker(now: () => number = Date.now) {
  const samples: { t: number; loaded: number }[] = [];
  return (loaded: number, total: number): UploadProgressDetail => {
    const t = now();
    samples.push({ t, loaded });
    while (samples.length > 2 && t - samples[0]!.t > RATE_WINDOW_MS) samples.shift();
    const first = samples[0]!;
    const span = t - first.t;
    const speed = span >= RATE_MIN_SPAN_MS && loaded > first.loaded ? ((loaded - first.loaded) / span) * 1000 : null;
    const percent = total > 0 ? Math.min(100, Math.round((loaded / total) * 100)) : 0;
    const etaS = speed && total > loaded ? Math.ceil((total - loaded) / speed) : null;
    return { loaded, total, percent, speedBps: speed, etaS };
  };
}

/** POST a form with real upload progress; resolves to a fetch `Response` so callers keep one error path. */
export function postWithUploadProgress(
  url: string,
  headers: HeadersInit,
  body: FormData,
  onProgress: (percent: number) => void,
  signal?: AbortSignal,
  onDetail?: (detail: UploadProgressDetail) => void,
): Promise<Response> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const rate = createRateTracker();
    xhr.open('POST', url);
    for (const [k, v] of Object.entries(headers as Record<string, string>)) xhr.setRequestHeader(k, v);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && e.total > 0) {
        onProgress(Math.min(100, Math.round((e.loaded / e.total) * 100)));
        onDetail?.(rate(e.loaded, e.total));
      }
    };
    xhr.onload = () => {
      onProgress(100);
      resolve(new Response(xhr.responseText, { status: xhr.status, headers: { 'Content-Type': 'application/json' } }));
    };
    xhr.onerror = () => reject(new TypeError('network'));
    xhr.onabort = () => reject(new DOMException('Aborted', 'AbortError'));
    if (signal) {
      if (signal.aborted) {
        reject(new DOMException('Aborted', 'AbortError'));
        return;
      }
      signal.addEventListener('abort', () => xhr.abort(), { once: true });
    }
    xhr.send(body);
  });
}
