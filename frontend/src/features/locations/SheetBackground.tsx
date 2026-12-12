// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Renders one page of a project PDF drawing (the CDE document a zone outline was drawn on) into a
 * canvas that fills its box, and reports the page aspect so the outline overlay matches it.
 */

import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { API_BASE, getAuthToken } from '@/shared/lib/api';
import { closePdf, openPdf, type RenderTask } from '@/shared/lib/pdfjs';

// Render width in CSS pixels; the canvas scales down with its box, so this only sets sharpness.
const RENDER_WIDTH = 1600;

export function SheetBackground({
  documentId,
  page,
  onAspect,
  onPageCount,
}: {
  documentId: string;
  page: number;
  /** Height divided by width of the rendered page. */
  onAspect: (aspect: number) => void;
  onPageCount?: (pages: number) => void;
}) {
  const { t } = useTranslation();
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    let task: RenderTask | null = null;
    let doc: Awaited<ReturnType<typeof openPdf>['promise']> | null = null;
    setFailed(false);
    (async () => {
      try {
        const token = getAuthToken();
        const res = await fetch(`${API_BASE}/v1/documents/${encodeURIComponent(documentId)}/download/`, {
          headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), 'X-DDC-Client': 'OE/1.0' },
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const buf = await res.arrayBuffer();
        if (cancelled) return;
        doc = await openPdf(buf).promise;
        // Cleanup already ran with doc still null; release the late arrival here.
        if (cancelled) {
          closePdf(doc);
          return;
        }
        onPageCount?.(doc.numPages);
        const pdfPage = await doc.getPage(Math.min(Math.max(1, page), doc.numPages));
        const base = pdfPage.getViewport({ scale: 1 });
        const viewport = pdfPage.getViewport({ scale: RENDER_WIDTH / base.width });
        const canvas = canvasRef.current;
        if (!canvas || cancelled) return;
        canvas.width = viewport.width;
        canvas.height = viewport.height;
        onAspect(viewport.height / viewport.width);
        task = pdfPage.render({ canvas, viewport });
        await task.promise;
      } catch (err) {
        if (!cancelled && (err as { name?: string })?.name !== 'RenderingCancelledException') setFailed(true);
      }
    })();
    return () => {
      cancelled = true;
      task?.cancel();
      closePdf(doc);
    };
    // Callbacks are notifications only; re-rendering on their identity would reload the PDF.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [documentId, page]);

  return (
    <>
      <canvas ref={canvasRef} className="absolute inset-0 h-full w-full bg-surface-primary" aria-hidden />
      {failed && (
        <span className="absolute left-2 top-2 rounded bg-surface-primary/80 px-2 py-1 text-2xs text-content-tertiary">
          {t('locations.sheet_failed', { defaultValue: 'The sheet could not be shown; outlines stay usable.' })}
        </span>
      )}
    </>
  );
}
