// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * "Read text" affordance for scanned sheets: a primary action for the current page, a secondary one for
 * every scanned page, and the progress chip. Placed beside the "no text layer" notice.
 */

import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { ScanText } from 'lucide-react';
import type { PDFDocumentProxy } from 'pdfjs-dist';
import { OcrStatusChip } from './OcrStatusChip';
import { readerLangs, useSheetOcr } from './useSheetOcr';
import { ocrPageStore, useOcrStoreVersion } from './pageStore';

export interface OcrReadActionProps {
  documentId: string | null;
  pdfDoc: PDFDocumentProxy | null;
  /** Current page (1-based). */
  page: number;
  /** 1-based pages that have no text layer. */
  scannedPages: number[];
  /** Languages of the document, when known (the UI language and English are always added). */
  documentLangs?: string[];
  className?: string;
}

export function OcrReadAction({ documentId, pdfDoc, page, scannedPages, documentLangs, className = '' }: OcrReadActionProps) {
  const { t, i18n } = useTranslation();
  useOcrStoreVersion();
  const langs = useMemo(() => readerLangs(i18n.language, documentLangs), [i18n.language, documentLangs]);
  const { state, run, cancel, dismiss } = useSheetOcr({ documentId, pdfDoc, langs });
  const docKey = documentId ?? 'local';
  const busy = state.status === 'models' || state.status === 'reading';
  const pending = scannedPages.filter((p) => !ocrPageStore.has(docKey, p));
  const currentScanned = scannedPages.includes(page);
  const currentDone = ocrPageStore.has(docKey, page);
  const showCurrent = currentScanned && !currentDone;

  if (!pdfDoc || (pending.length === 0 && state.status === 'idle')) return null;

  return (
    <div className={`flex flex-col gap-1.5 ${className}`} data-testid="takeoff-ocr-action">
      {!busy && (showCurrent || pending.length > 1) && (
        <div className="flex flex-wrap items-center gap-2">
          {showCurrent && (
            <button
              type="button"
              onClick={() => void run([page])}
              title={t('takeoff.ocr.read_button_hint', { defaultValue: 'Reads the scanned page on this device. Nothing is uploaded.' })}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-oe-blue px-3 text-xs font-semibold text-white shadow-sm transition-colors hover:bg-oe-blue-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-oe-blue motion-reduce:transition-none"
            >
              <ScanText size={14} aria-hidden="true" />
              {t('takeoff.ocr.read_button', { defaultValue: 'Read text' })}
            </button>
          )}
          {pending.length > (showCurrent ? 1 : 0) && (
            <button
              type="button"
              onClick={() => void run(pending)}
              className="inline-flex h-8 items-center rounded-lg border border-border-light px-3 text-xs font-medium text-content-secondary transition-colors hover:bg-surface-secondary hover:text-content-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-oe-blue motion-reduce:transition-none"
            >
              {t('takeoff.ocr.read_all', { defaultValue: 'Read all scanned pages ({{n}})', n: pending.length })}
            </button>
          )}
        </div>
      )}
      <OcrStatusChip state={state} onCancel={cancel} onDismiss={dismiss} onRetry={() => void run(pending.length ? pending : [page])} />
    </div>
  );
}
