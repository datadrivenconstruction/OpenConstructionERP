// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Per-sheet OCR result cache: a small in-memory LRU in front of IndexedDB, so reopening a sheet (or the
 * browser) never reads it twice. Keys carry everything that changes the answer: document identity and
 * content stamp, page, requested languages, read scale and the engine version.
 */

import type { OcrPage } from './types';

/** Bump when the reader's output changes in a way a stored result should not survive. */
export const ENGINE_VERSION = 'ppocrv5-1';

export interface CacheKeyParts {
  /** Stable identity of the sheet's content (document id plus a stamp such as size or revision). */
  sheet: string;
  page: number;
  langs: readonly string[];
  pxPerUnit: number;
}

export function cacheKey(p: CacheKeyParts): string {
  const langs = [...new Set(p.langs.map((l) => l.toLowerCase().split(/[-_]/)[0]))].sort().join('+');
  return `${ENGINE_VERSION}|${p.sheet}|${p.page}|${langs}|${Math.round(p.pxPerUnit * 10000)}`;
}

/** Persistent half; the default talks to IndexedDB, tests inject a map. */
export interface KvStore {
  get(key: string): Promise<OcrPage | undefined>;
  set(key: string, value: OcrPage): Promise<void>;
  delete(key: string): Promise<void>;
  keys(): Promise<string[]>;
}

export function memoryKv(): KvStore {
  const m = new Map<string, OcrPage>();
  return {
    get: async (k) => m.get(k),
    set: async (k, v) => void m.set(k, v),
    delete: async (k) => void m.delete(k),
    keys: async () => [...m.keys()],
  };
}

export function indexedDbKv(name = 'oe-ocr-results'): KvStore | null {
  if (typeof indexedDB === 'undefined') return null;
  let dbp: Promise<IDBDatabase> | null = null;
  const open = () =>
    (dbp ??= new Promise<IDBDatabase>((resolve, reject) => {
      const req = indexedDB.open(name, 1);
      req.onupgradeneeded = () => req.result.createObjectStore('pages');
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    }));
  const tx = async <T>(mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> => {
    const db = await open();
    return new Promise<T>((resolve, reject) => {
      const r = fn(db.transaction('pages', mode).objectStore('pages'));
      r.onsuccess = () => resolve(r.result);
      r.onerror = () => reject(r.error);
    });
  };
  return {
    get: (k) => tx<OcrPage | undefined>('readonly', (s) => s.get(k)),
    set: async (k, v) => void (await tx('readwrite', (s) => s.put(v, k))),
    delete: async (k) => void (await tx('readwrite', (s) => s.delete(k))),
    keys: async () => (await tx('readonly', (s) => s.getAllKeys())).map(String),
  };
}

function approxBytes(p: OcrPage): number {
  let n = 256;
  for (const l of p.lines) n += 160 + l.text.length * 24;
  return n;
}

export interface OcrResultCache {
  get(key: string): Promise<OcrPage | undefined>;
  put(key: string, page: OcrPage): Promise<void>;
  /** Drop every entry of one sheet. */
  forgetSheet(sheet: string): Promise<void>;
  /** Bytes currently held in memory (approximate). */
  memoryBytes(): number;
}

/** `memoryCapBytes` bounds the in-memory layer; the persistent layer is trimmed to `maxEntries`. */
export function createResultCache(kv: KvStore | null = indexedDbKv(), memoryCapBytes = 16 * 1024 * 1024, maxEntries = 400): OcrResultCache {
  const mem = new Map<string, { page: OcrPage; bytes: number }>();
  let total = 0;
  const touch = (key: string, page: OcrPage) => {
    const old = mem.get(key);
    if (old) total -= old.bytes;
    mem.delete(key);
    const bytes = approxBytes(page);
    mem.set(key, { page, bytes });
    total += bytes;
    while (total > memoryCapBytes && mem.size > 1) {
      const oldest = mem.keys().next().value as string;
      total -= mem.get(oldest)!.bytes;
      mem.delete(oldest);
    }
  };
  return {
    async get(key) {
      const hit = mem.get(key);
      if (hit) {
        touch(key, hit.page);
        return hit.page;
      }
      const stored = await kv?.get(key).catch(() => undefined);
      if (stored) touch(key, stored);
      return stored;
    },
    async put(key, page) {
      touch(key, page);
      if (!kv) return;
      try {
        await kv.set(key, page);
        const keys = await kv.keys();
        for (const k of keys.slice(0, Math.max(0, keys.length - maxEntries))) await kv.delete(k);
      } catch {
        /* storage full or blocked: the in-memory copy still serves this session */
      }
    },
    async forgetSheet(sheet) {
      const needle = `|${sheet}|`;
      for (const k of [...mem.keys()]) if (k.includes(needle)) (total -= mem.get(k)!.bytes), mem.delete(k);
      for (const k of (await kv?.keys().catch(() => [])) ?? []) if (k.includes(needle)) await kv?.delete(k).catch(() => undefined);
    },
    memoryBytes: () => total,
  };
}
