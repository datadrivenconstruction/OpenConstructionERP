import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import clsx from 'clsx';
import type { PDFPageProxy } from '@/shared/lib/pdfjs';
import { clampPan, fitView, panBy, zoomAt, type Size, type View } from './lib/viewport';

export interface Align {
  scale: number;
  dx: number;
  dy: number;
}
export const IDENTITY: Align = { scale: 1, dx: 0, dy: 0 };

interface PageCanvasProps {
  page: PDFPageProxy | null;
  view: View;
  box: Size;
  align?: Align;
  className?: string;
}

/** Rasterises one PDF page into the pane at the current view; the old bitmap stays until the new one is ready. */
export function PageCanvas({ page, view, box, align = IDENTITY, className }: PageCanvasProps) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    if (!page || !canvas || box.w < 2 || box.h < 2) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const off = document.createElement('canvas');
    off.width = Math.max(1, Math.round(box.w * dpr));
    off.height = Math.max(1, Math.round(box.h * dpr));
    const ctx = off.getContext('2d');
    if (!ctx) return;
    ctx.fillStyle = '#fff';
    let task: ReturnType<PDFPageProxy['render']> | null = null;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      const viewport = page.getViewport({ scale: view.zoom * align.scale * dpr });
      const tx = (view.panX + view.zoom * align.dx) * dpr;
      const ty = (view.panY + view.zoom * align.dy) * dpr;
      // White sheet only under the page itself, so panning past the edge shows the pane background.
      ctx.fillRect(tx, ty, viewport.width, viewport.height);
      task = page.render({ canvasContext: ctx, viewport, transform: [1, 0, 0, 1, tx, ty], canvas: off, background: 'rgba(0,0,0,0)' });
      task.promise
        .then(() => {
          if (cancelled) return;
          canvas.width = off.width;
          canvas.height = off.height;
          canvas.getContext('2d')?.drawImage(off, 0, 0);
        })
        .catch(() => undefined);
    }, 40);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      task?.cancel();
    };
  }, [page, view, box, align]);
  return (
    <canvas
      ref={ref}
      aria-hidden="true"
      className={clsx('absolute inset-0 h-full w-full', className)}
      style={{ width: box.w, height: box.h }}
    />
  );
}

interface SheetPaneProps {
  label: string;
  sublabel?: string;
  pageSize: Size;
  view: View | null;
  onView: (v: View) => void;
  onBox?: (b: Size) => void;
  children: (box: Size, view: View) => ReactNode;
  tone?: 'old' | 'new' | 'neutral';
  className?: string;
  /** Extra controls in the pane header (right side). */
  actions?: ReactNode;
}

/** A pannable, zoomable pane. Wheel zooms at the cursor, drag pans, arrows pan, +/-/0 zoom and fit. */
export function SheetPane({ label, sublabel, pageSize, view, onView, onBox, children, tone = 'neutral', className, actions }: SheetPaneProps) {
  const host = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState<Size>({ w: 0, h: 0 });
  const drag = useRef<{ x: number; y: number } | null>(null);
  const fitted = useRef(false);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const ro = new ResizeObserver(() => {
      const b = { w: el.clientWidth, h: el.clientHeight };
      setBox(b);
      onBox?.(b);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [onBox]);

  useEffect(() => {
    if (!fitted.current && box.w > 0 && pageSize.w > 0) {
      fitted.current = true;
      onView(fitView(pageSize, box));
    }
  }, [box, pageSize, onView]);

  const set = useCallback((v: View) => onView(clampPan(v, pageSize, box)), [onView, pageSize, box]);
  const cur = view ?? fitView(pageSize, box);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      const factor = Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015));
      set(zoomAt(cur, factor, e.clientX - r.left, e.clientY - r.top));
    };
    el.addEventListener('wheel', wheel, { passive: false });
    return () => el.removeEventListener('wheel', wheel);
  }, [cur, set]);

  const onKey = (e: React.KeyboardEvent) => {
    const step = e.shiftKey ? 160 : 48;
    const map: Record<string, () => void> = {
      ArrowLeft: () => set(panBy(cur, step, 0)),
      ArrowRight: () => set(panBy(cur, -step, 0)),
      ArrowUp: () => set(panBy(cur, 0, step)),
      ArrowDown: () => set(panBy(cur, 0, -step)),
      '+': () => set(zoomAt(cur, 1.25, box.w / 2, box.h / 2)),
      '=': () => set(zoomAt(cur, 1.25, box.w / 2, box.h / 2)),
      '-': () => set(zoomAt(cur, 0.8, box.w / 2, box.h / 2)),
      '0': () => set(fitView(pageSize, box)),
    };
    const fn = map[e.key];
    if (fn) {
      e.preventDefault();
      fn();
    }
  };

  const dot = tone === 'old' ? 'bg-semantic-error' : tone === 'new' ? 'bg-semantic-success' : 'bg-content-tertiary';
  return (
    <section className={clsx('flex min-h-0 min-w-0 flex-1 flex-col', className)} aria-label={label}>
      <header className="flex h-9 shrink-0 items-center gap-2 px-3 text-xs">
        <span aria-hidden="true" className={clsx('h-2 w-2 rounded-full', dot)} />
        <span className="truncate font-medium text-content-primary">{label}</span>
        {sublabel && <span className="truncate text-content-tertiary">{sublabel}</span>}
        <span className="ms-auto flex items-center gap-1">{actions}</span>
      </header>
      <div
        ref={host}
        role="application"
        aria-label={label}
        tabIndex={0}
        onKeyDown={onKey}
        onPointerDown={(e) => {
          if (e.button !== 0) return;
          drag.current = { x: e.clientX, y: e.clientY };
          e.currentTarget.setPointerCapture(e.pointerId);
        }}
        onPointerMove={(e) => {
          if (!drag.current) return;
          const dx = e.clientX - drag.current.x;
          const dy = e.clientY - drag.current.y;
          drag.current = { x: e.clientX, y: e.clientY };
          set(panBy(cur, dx, dy));
        }}
        onPointerUp={() => (drag.current = null)}
        onDoubleClick={() => set(fitView(pageSize, box))}
        className="relative min-h-0 flex-1 cursor-grab touch-none overflow-hidden rounded-lg border border-border-light bg-surface-secondary outline-none focus-visible:ring-2 focus-visible:ring-oe-blue active:cursor-grabbing"
      >
        {children(box, cur)}
      </div>
    </section>
  );
}
