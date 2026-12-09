// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** State machine behind the OCR affordance: read one or several pages of an open PDF, with progress. */

import { useCallback, useEffect, useRef, useState } from 'react';
import type { PDFDocumentProxy } from 'pdfjs-dist';
import { sheetOcr } from '../lib/ocr/client';
import { scriptsForLangs, primaryLang } from '../lib/ocr/models';
import { ocrPageOnServer } from '../lib/ocr/server-ocr';
import type { OcrPage, OcrProgress } from '../lib/ocr/types';
import { OCR_DPI, pdfPageSource } from './pdfPageSource';
import { ocrDocKeyFor, ocrPageStore } from './pageStore';

export type OcrStatus = 'idle' | 'models' | 'reading' | 'done' | 'error';

export interface SheetOcrState {
  status: OcrStatus;
  /** Page being read (1-based) and how many are queued in this run. */
  page: number | null;
  index: number;
  total: number;
  /** 0..1 over the whole run. */
  fraction: number;
  loadedBytes: number;
  totalBytes: number;
  /** Lines found so far across the run. */
  lines: number;
  engine: OcrPage['engine'] | null;
  error: string | null;
}

const IDLE: SheetOcrState = { status: 'idle', page: null, index: 0, total: 0, fraction: 0, loadedBytes: 0, totalBytes: 0, lines: 0, engine: null, error: null };

/** Reader languages for a UI language: its own plus English (drawings mix English abbreviations in). */
export function readerLangs(uiLang: string | undefined, documentLangs?: readonly string[]): string[] {
  const want = [...(documentLangs ?? []), uiLang ? primaryLang(uiLang) : '', 'en'].filter(Boolean);
  const supported = want.filter((l) => scriptsForLangs([l]).unsupported.length === 0);
  return [...new Set(supported.length ? supported : ['en'])];
}

export interface UseSheetOcrArgs {
  /** Key of the document in the page store and the server routes; `null` for a local file (no server fallback). */
  documentId: string | null;
  pdfDoc: PDFDocumentProxy | null;
  langs: string[];
}

export function useSheetOcr({ documentId, pdfDoc, langs }: UseSheetOcrArgs) {
  const [state, setState] = useState<SheetOcrState>(IDLE);
  const abortRef = useRef<AbortController | null>(null);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      abortRef.current?.abort();
    };
  }, []);
  // a different document invalidates a run in progress
  useEffect(() => {
    abortRef.current?.abort();
    setState(IDLE);
  }, [pdfDoc, documentId]);

  const docKey = ocrDocKeyFor(documentId, pdfDoc);
  const sheetId = `${docKey}:${pdfDoc?.fingerprints?.[0] ?? pdfDoc?.numPages ?? '0'}`;

  const run = useCallback(
    async (pageNumbers: number[]) => {
      if (!pdfDoc || pageNumbers.length === 0) return;
      abortRef.current?.abort();
      const ac = new AbortController();
      abortRef.current = ac;
      const total = pageNumbers.length;
      let lines = 0;
      let engine: OcrPage['engine'] | null = null;
      const set = (patch: Partial<SheetOcrState>) => alive.current && !ac.signal.aborted && setState((s) => ({ ...s, ...patch }));
      setState({ ...IDLE, status: 'reading', total, page: pageNumbers[0]! });
      try {
        for (let i = 0; i < total; i++) {
          const n = pageNumbers[i]!;
          set({ page: n, index: i });
          const pdfPage = await pdfDoc.getPage(n);
          const { source, pxPerUnit } = pdfPageSource(pdfPage, OCR_DPI);
          const onProgress = (p: OcrProgress) =>
            set({
              status: p.phase === 'models' ? 'models' : 'reading',
              fraction: (i + (p.phase === 'models' ? 0 : p.fraction)) / total,
              loadedBytes: p.loadedBytes ?? 0,
              totalBytes: p.totalBytes ?? 0,
              lines: lines + (p.lines ?? 0),
            });
          const result = await sheetOcr().read({
            sheet: sheetId,
            page: n,
            pxPerUnit,
            source,
            langs,
            signal: ac.signal,
            onProgress,
            fallback: documentId ? () => ocrPageOnServer(documentId, n, langs, ac.signal) : undefined,
          });
          pdfPage.cleanup();
          lines += result.lines.length;
          engine = result.engine;
          ocrPageStore.set(docKey, n, result);
          set({ lines, engine, fraction: (i + 1) / total });
        }
        set({ status: 'done', fraction: 1, engine, page: null });
      } catch (e) {
        if ((e as Error).name === 'AbortError') return;
        set({ status: 'error', error: (e as Error).message || 'OCR failed' });
      }
    },
    [pdfDoc, docKey, documentId, langs, sheetId],
  );

  const cancel = useCallback(() => {
    abortRef.current?.abort();
    setState(IDLE);
  }, []);
  const dismiss = useCallback(() => setState(IDLE), []);

  return { state, run, cancel, dismiss };
}
