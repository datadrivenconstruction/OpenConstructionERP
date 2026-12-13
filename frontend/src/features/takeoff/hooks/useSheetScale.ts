// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useEffect, useState } from 'react';
import { analyzeSheetScale, type SheetScaleAnalysis } from '../lib/scale/engine';
import { buildLines, runsFromTextItems, type PdfTextItemLike } from '../lib/scale/text';
import type { VectorSheet } from '../lib/vector/sheet';

interface TextPage {
  getViewport(p: { scale: number }): { transform: number[]; width: number; height: number };
  getTextContent(): Promise<{ items: ReadonlyArray<object> }>;
}

export interface SheetScaleDoc {
  getPage(n: number): Promise<TextPage>;
}

export type SheetScaleState =
  | { status: 'idle' | 'analyzing' | 'error'; analysis: null }
  | { status: 'done'; analysis: SheetScaleAnalysis };

/**
 * Runs the scale engine for one page once its vector sheet is settled
 * (`sheetSettled`). Analysis is deferred a frame so the UI never blocks on it.
 */
export function useSheetScale(args: {
  doc: SheetScaleDoc | null;
  pageNumber: number;
  sheet: VectorSheet | null;
  sheetSettled: boolean;
  humanRatio: number | null;
  enabled: boolean;
}): SheetScaleState {
  const { doc, pageNumber, sheet, sheetSettled, humanRatio, enabled } = args;
  const [state, setState] = useState<SheetScaleState>({ status: 'idle', analysis: null });
  useEffect(() => {
    if (!doc || !enabled || !sheetSettled) {
      setState({ status: 'idle', analysis: null });
      return;
    }
    let cancelled = false;
    setState({ status: 'analyzing', analysis: null });
    (async () => {
      try {
        const page = await doc.getPage(pageNumber);
        const vp = page.getViewport({ scale: 1 });
        const tc = await page.getTextContent();
        if (cancelled) return;
        const items = tc.items.filter(
          (i): i is PdfTextItemLike =>
            typeof (i as { str?: unknown }).str === 'string' && Array.isArray((i as { transform?: unknown }).transform),
        );
        const lines = buildLines(runsFromTextItems(items, vp.transform as [number, number, number, number, number, number]));
        await new Promise((r) => setTimeout(r, 0));
        if (cancelled) return;
        const analysis = analyzeSheetScale({
          lines, sheet, pageWidth: vp.width, pageHeight: vp.height, humanRatio,
        });
        if (!cancelled) setState({ status: 'done', analysis });
      } catch {
        if (!cancelled) setState({ status: 'error', analysis: null });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [doc, pageNumber, sheet, sheetSettled, humanRatio, enabled]);
  return state;
}
