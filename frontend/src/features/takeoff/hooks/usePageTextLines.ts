// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useEffect, useState } from 'react';
import { buildLines, runsFromTextItems, type PdfTextItemLike, type TextLine } from '../lib/scale/text';
import type { SheetScaleDoc } from './useSheetScale';

/** Positioned text lines of one page, in PDF user units (the space measurement points live in). */
export function usePageTextLines(doc: SheetScaleDoc | null, pageNumber: number): readonly TextLine[] {
  const [lines, setLines] = useState<readonly TextLine[]>([]);
  useEffect(() => {
    if (!doc) {
      setLines([]);
      return;
    }
    let cancelled = false;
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
        setLines(buildLines(runsFromTextItems(items, vp.transform as [number, number, number, number, number, number])));
      } catch {
        if (!cancelled) setLines([]);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [doc, pageNumber]);
  return lines;
}
