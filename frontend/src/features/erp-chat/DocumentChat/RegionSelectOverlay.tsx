// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import { useTranslation } from 'react-i18next';
import type { Point2, RegionMode } from './useChatRegionStore';

/** A drag shorter than this (CSS px) in both directions is a stray click, not a selection. */
export const MIN_REGION_DRAG_PX = 4;

export interface RegionSelectOverlayProps {
  mode: RegionMode;
  /** Client-px points of the finished gesture: two corners for a rectangle, the path for a lasso. */
  onDone: (points: Point2[], mode: RegionMode) => void;
  onCancel: () => void;
  /** Cover the whole window instead of the positioned host. */
  fixed?: boolean;
}

/** True when the gesture moved far enough to count as a selection. */
export function isRealDrag(points: Point2[]): boolean {
  if (points.length < 2) return false;
  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  for (const p of points) {
    x0 = Math.min(x0, p.x);
    x1 = Math.max(x1, p.x);
    y0 = Math.min(y0, p.y);
    y1 = Math.max(y1, p.y);
  }
  return x1 - x0 >= MIN_REGION_DRAG_PX && y1 - y0 >= MIN_REGION_DRAG_PX;
}

/**
 * Transparent cover over a drawing or the whole window: press and drag a
 * rectangle or a freehand loop, release to finish. Esc cancels.
 */
export function RegionSelectOverlay({ mode, onDone, onCancel, fixed = false }: RegionSelectOverlayProps) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  const clientPts = useRef<Point2[]>([]);
  const [local, setLocal] = useState<Point2[]>([]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        onCancel();
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [onCancel]);

  const toLocal = (p: Point2): Point2 => {
    const r = ref.current?.getBoundingClientRect();
    return { x: p.x - (r?.left ?? 0), y: p.y - (r?.top ?? 0) };
  };

  const onDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture?.(e.pointerId);
    const p = { x: e.clientX, y: e.clientY };
    clientPts.current = [p];
    setLocal([toLocal(p)]);
  };
  const onMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (clientPts.current.length === 0) return;
    const p = { x: e.clientX, y: e.clientY };
    if (mode === 'lasso') clientPts.current.push(p);
    else clientPts.current = [clientPts.current[0]!, p];
    setLocal(clientPts.current.map(toLocal));
  };
  const onUp = (e: ReactPointerEvent<HTMLDivElement>) => {
    const pts = clientPts.current;
    clientPts.current = [];
    setLocal([]);
    e.currentTarget.releasePointerCapture?.(e.pointerId);
    if (pts.length === 0) return;
    if (isRealDrag(pts)) onDone(pts, mode);
  };

  let shape: JSX.Element | null = null;
  if (local.length > 1) {
    if (mode === 'lasso') {
      shape = (
        <polygon
          points={local.map((p) => `${p.x},${p.y}`).join(' ')}
          fill="rgba(0,113,227,0.12)"
          stroke="#0071e3"
          strokeWidth={1.5}
          strokeDasharray="5 3"
        />
      );
    } else {
      const a = local[0]!;
      const b = local[local.length - 1]!;
      shape = (
        <rect
          x={Math.min(a.x, b.x)}
          y={Math.min(a.y, b.y)}
          width={Math.abs(a.x - b.x)}
          height={Math.abs(a.y - b.y)}
          fill="rgba(0,113,227,0.12)"
          stroke="#0071e3"
          strokeWidth={1.5}
          strokeDasharray="5 3"
        />
      );
    }
  }

  return (
    <div
      ref={ref}
      data-testid="chat-region-overlay"
      role="application"
      aria-label={t('chat.region.draw_hint', { defaultValue: 'Drag to select an area. Esc cancels.' })}
      className={`${fixed ? 'fixed' : 'absolute'} inset-0 z-[90] cursor-crosshair touch-none select-none`}
      onPointerDown={onDown}
      onPointerMove={onMove}
      onPointerUp={onUp}
      onPointerCancel={() => {
        clientPts.current = [];
        setLocal([]);
      }}
    >
      <svg className="pointer-events-none absolute inset-0 h-full w-full" aria-hidden>
        {shape}
      </svg>
      <p className="pointer-events-none absolute start-1/2 top-2 -translate-x-1/2 rounded-md bg-black/70 px-2 py-1 text-xs text-white">
        {mode === 'lasso'
          ? t('chat.region.hint_lasso', { defaultValue: 'Draw around the area. Esc cancels.' })
          : t('chat.region.hint_rect', { defaultValue: 'Drag a rectangle. Esc cancels.' })}
      </p>
    </div>
  );
}
