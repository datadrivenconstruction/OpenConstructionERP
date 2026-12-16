import { useEffect, useState } from 'react';
import { closePdf, type PDFDocumentProxy } from '@/shared/lib/pdfjs';
import { loadPdf, takeoffPdfUrl } from '@/features/drawing-compare/lib/pdfSheet';

export interface PdfState {
  doc: PDFDocumentProxy | null;
  loading: boolean;
  error: string | null;
}

/** Loads a takeoff document's PDF once and releases the worker copy on change or unmount. */
export function usePdfDoc(documentId: string | null): PdfState {
  const [state, setState] = useState<PdfState>({ doc: null, loading: !!documentId, error: null });
  useEffect(() => {
    if (!documentId) {
      setState({ doc: null, loading: false, error: null });
      return;
    }
    let cancelled = false;
    let opened: PDFDocumentProxy | null = null;
    setState({ doc: null, loading: true, error: null });
    loadPdf(takeoffPdfUrl(documentId))
      .then((doc) => {
        if (cancelled) {
          closePdf(doc);
          return;
        }
        opened = doc;
        setState({ doc, loading: false, error: null });
      })
      .catch((e: unknown) => {
        if (!cancelled) setState({ doc: null, loading: false, error: e instanceof Error ? e.message : String(e) });
      });
    return () => {
      cancelled = true;
      closePdf(opened);
    };
  }, [documentId]);
  return state;
}
