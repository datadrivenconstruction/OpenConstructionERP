// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The OCR engine: model loading with progress on top of `readPage`. Runtime-agnostic (the worker passes
 * onnxruntime-web, tests pass the same package under Node), so everything except the message glue in
 * `ocr.worker.ts` is testable.
 */

import { createOrtBackend, type OrtBackend, type OrtLike } from './ort-backend';
import { pinsForScripts, scriptsForLangs, totalBytes } from './models';
import type { ModelStore } from './model-store';
import { readPage } from './pipeline';
import type { OcrOptions, OcrPage, OcrProgress, RasterSource } from './types';

export interface OcrEngine {
  /** Load (download, verify, cache, build sessions) what the languages need. */
  prepare(langs: readonly string[], onProgress?: (p: OcrProgress) => void): Promise<void>;
  read(source: RasterSource, options?: OcrOptions): Promise<OcrPage>;
  dispose(): Promise<void>;
}

export function createOcrEngine(ort: OrtLike, store: ModelStore, sessionOptions?: Record<string, unknown>): OcrEngine {
  let report: ((p: OcrProgress) => void) | undefined;
  let loaded = 0;
  let total = 0;
  const backend: OrtBackend = createOrtBackend(
    ort,
    (file) =>
      store.load(file, (n) => {
        loaded += n;
        report?.({ phase: 'models', fraction: total ? Math.min(0.99, loaded / total) * 0.5 : 0, loadedBytes: loaded, totalBytes: total });
      }),
    sessionOptions,
  );

  async function prepare(langs: readonly string[], onProgress?: (p: OcrProgress) => void) {
    const { scripts } = scriptsForLangs(langs);
    const pins = pinsForScripts(scripts);
    const missing: typeof pins = [];
    for (const p of pins) if (!(await store.isCached(p.file))) missing.push(p);
    loaded = 0;
    total = totalBytes(missing);
    report = onProgress;
    if (missing.length) onProgress?.({ phase: 'models', fraction: 0, loadedBytes: 0, totalBytes: total });
    try {
      await backend.prepare(scripts);
    } finally {
      report = undefined;
    }
  }

  return {
    prepare,
    async read(source, options = {}) {
      await prepare(options.langs ?? ['en'], options.onProgress);
      // model phase is the first half of the bar only when something had to be downloaded
      return readPage(source, backend, options);
    },
    dispose: () => backend.dispose(),
  };
}
