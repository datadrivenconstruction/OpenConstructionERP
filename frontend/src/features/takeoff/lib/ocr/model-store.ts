// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Download, verify and cache the OCR model files.
 *
 * Files come from the same origin as the app (`/api/v1/takeoff/ocr/models/<file>`), so an offline desktop
 * install works once the files are on disk, and no third party sees a drawing or a request. Each file is
 * checked against the sha256 and size pinned in `models.ts` before it is used, on every load (hashing 16 MB
 * takes a few tens of milliseconds); a mismatch is discarded and fetched again once, then reported.
 * Verified bytes are kept in the browser's Cache Storage so later sessions need no network.
 */

import { modelByFile, modelUrl, type ModelPin } from './models';

export class ModelIntegrityError extends Error {
  constructor(public readonly file: string, detail: string) {
    super(`OCR model ${file}: ${detail}`);
    this.name = 'ModelIntegrityError';
  }
}

export class ModelUnavailableError extends Error {
  constructor(public readonly file: string, public readonly status: number) {
    super(`OCR model ${file} is not available (${status})`);
    this.name = 'ModelUnavailableError';
  }
}

/** The slice of Cache Storage used here; absent in non-secure contexts and some webviews. */
export interface CacheLike {
  match(url: string): Promise<Response | undefined>;
  put(url: string, response: Response): Promise<void>;
  delete(url: string): Promise<boolean>;
}

export interface ModelStoreDeps {
  fetch?: typeof fetch;
  cache?: CacheLike | null;
  /** Hex sha256 of bytes; defaults to Web Crypto. */
  sha256?: (bytes: Uint8Array) => Promise<string>;
  urlFor?: (file: string) => string;
}

export const CACHE_NAME = 'oe-ocr-models-v1';

export async function webCryptoSha256(bytes: Uint8Array): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', bytes as BufferSource);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('');
}

async function openDefaultCache(): Promise<CacheLike | null> {
  try {
    if (typeof caches === 'undefined') return null;
    return await caches.open(CACHE_NAME);
  } catch {
    return null;
  }
}

export interface ModelStore {
  /** Verified bytes of a pinned file. `onBytes` is called with the count of newly downloaded bytes. */
  load(file: string, onBytes?: (n: number) => void): Promise<Uint8Array>;
  /** Whether a verified copy is already in the local cache (no network). */
  isCached(file: string): Promise<boolean>;
  /** Forget every cached file. */
  clear(): Promise<void>;
}

export function createModelStore(deps: ModelStoreDeps = {}): ModelStore {
  const doFetch = deps.fetch ?? ((...a: Parameters<typeof fetch>) => fetch(...a));
  const sha = deps.sha256 ?? webCryptoSha256;
  const urlFor = deps.urlFor ?? modelUrl;
  let cachePromise: Promise<CacheLike | null> | null = null;
  const getCache = () => (cachePromise ??= deps.cache !== undefined ? Promise.resolve(deps.cache) : openDefaultCache());
  const inflight = new Map<string, Promise<Uint8Array>>();

  async function verify(pin: ModelPin, bytes: Uint8Array): Promise<void> {
    if (bytes.byteLength !== pin.size) throw new ModelIntegrityError(pin.file, `size ${bytes.byteLength}, expected ${pin.size}`);
    if ((await sha(bytes)) !== pin.sha256) throw new ModelIntegrityError(pin.file, 'sha256 does not match the pinned value');
  }

  async function download(pin: ModelPin, onBytes?: (n: number) => void): Promise<Uint8Array> {
    const res = await doFetch(urlFor(pin.file), { credentials: 'same-origin' });
    if (!res.ok) throw new ModelUnavailableError(pin.file, res.status);
    const out = new Uint8Array(pin.size);
    let got = 0;
    if (res.body) {
      const reader = res.body.getReader();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        // a host that streams more than the pinned size is wrong, stop before buffering it
        if (got + value.byteLength > pin.size) throw new ModelIntegrityError(pin.file, 'response is larger than the pinned size');
        out.set(value, got);
        got += value.byteLength;
        onBytes?.(value.byteLength);
      }
    } else {
      const buf = new Uint8Array(await res.arrayBuffer());
      if (buf.byteLength > pin.size) throw new ModelIntegrityError(pin.file, 'response is larger than the pinned size');
      out.set(buf, 0);
      got = buf.byteLength;
      onBytes?.(got);
    }
    return got === pin.size ? out : out.subarray(0, got);
  }

  async function loadOnce(file: string, onBytes?: (n: number) => void): Promise<Uint8Array> {
    const pin = modelByFile(file);
    if (!pin) throw new ModelIntegrityError(file, 'not a pinned model file');
    const cache = await getCache();
    const key = urlFor(file);
    if (cache) {
      const hit = await cache.match(key).catch(() => undefined);
      if (hit) {
        const bytes = new Uint8Array(await hit.arrayBuffer());
        try {
          await verify(pin, bytes);
          return bytes;
        } catch {
          await cache.delete(key).catch(() => false);
        }
      }
    }
    let lastError: unknown;
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        const bytes = await download(pin, onBytes);
        await verify(pin, bytes);
        if (cache) await cache.put(key, new Response(bytes as BufferSource, { headers: { 'content-type': 'application/octet-stream' } })).catch(() => undefined);
        return bytes;
      } catch (e) {
        lastError = e;
        // an unavailable file will not appear on retry
        if (e instanceof ModelUnavailableError) break;
      }
    }
    throw lastError;
  }

  return {
    load(file, onBytes) {
      // concurrent callers share one download; each still gets the byte progress only once, via the first
      let p = inflight.get(file);
      if (!p) {
        p = loadOnce(file, onBytes).finally(() => inflight.delete(file));
        inflight.set(file, p);
      }
      return p;
    },
    async isCached(file) {
      const pin = modelByFile(file);
      const cache = await getCache();
      if (!pin || !cache) return false;
      const hit = await cache.match(urlFor(file)).catch(() => undefined);
      return !!hit && Number(hit.headers.get('content-length') ?? pin.size) === pin.size;
    },
    async clear() {
      try {
        if (typeof caches !== 'undefined') await caches.delete(CACHE_NAME);
      } catch {
        /* nothing to clear */
      }
      cachePromise = null;
    },
  };
}
