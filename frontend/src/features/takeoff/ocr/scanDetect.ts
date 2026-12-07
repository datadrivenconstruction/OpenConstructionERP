// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Client-side check for pages without a text layer, for PDFs that are not stored yet. */

import type { PDFDocumentProxy } from 'pdfjs-dist';

/** Pages past this are not probed: a huge set is judged on its first pages. */
export const SCAN_PROBE_MAX_PAGES = 400;

/** 1-based pages whose text layer holds no visible text (scanned drawings). Never throws; a failed page counts as scanned. */
export async function findPagesWithoutText(pdf: Pick<PDFDocumentProxy, 'numPages' | 'getPage'>, signal?: AbortSignal): Promise<number[]> {
  const out: number[] = [];
  const last = Math.min(pdf.numPages, SCAN_PROBE_MAX_PAGES);
  for (let n = 1; n <= last; n++) {
    if (signal?.aborted) return out;
    try {
      const page = await pdf.getPage(n);
      const content = await page.getTextContent();
      const hasText = content.items.some((it) => typeof (it as { str?: unknown }).str === 'string' && (it as { str: string }).str.trim() !== '');
      page.cleanup();
      if (!hasText) out.push(n);
    } catch {
      out.push(n);
    }
  }
  return out;
}
