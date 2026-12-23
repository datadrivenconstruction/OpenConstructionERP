// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * One-click room layer: hover shows the exact boundary the detector would take,
 * click adds it as a measurement, Shift+A proposes every room on the sheet.
 *
 * The layer owns detection, preview and keyboard. It never mutates the
 * measurement list itself: commits go out through callbacks so the viewer's
 * own undo stack stays the single source of truth.
 */

import { Check, Info, TriangleAlert } from 'lucide-react';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { loadVectorSheet, type VectorPageSource } from '../../lib/vector/sheet';
import { createOneClick, type OneClickApi } from '../../lib/oneclick/client';
import { unitsPerMetre, type ScaleLike } from '../../lib/oneclick/convert';
import { FAIL_TEXT, REASON_PLURAL, REASON_TEXT, reasonParams } from '../../lib/oneclick/reasons';
import type { FailureDiagnostics, ReasonCode, RoomProposal, WallProposal } from '../../lib/oneclick/types';
import { confidenceBand } from '../../lib/confidenceBand';
import { easeOutCubic, paintOpenEnds, paintRoom, paintWall, readPalette } from './paint';

export interface OneClickLayerProps {
  pdfDoc: { getPage(n: number): Promise<VectorPageSource> } | null;
  pageNumber: number;
  zoom: number;
  cssWidth: number;
  cssHeight: number;
  scale: ScaleLike;
  /** Net area of a room (viewer units squared) as display text. */
  formatArea: (viewerArea: number) => string;
  /** Ids of measurements currently on the page, to tell "already added" from "new". */
  existingIds: ReadonlySet<string>;
  onCommitRoom: (room: RoomProposal) => string | null;
  onCommitWall: (wall: WallProposal) => string | null;
  onCommitAll: (rooms: RoomProposal[]) => void;
  onExit: () => void;
}

type Hover =
  | { kind: 'room'; room: RoomProposal }
  | { kind: 'wall'; wall: WallProposal }
  | { kind: 'fail'; diag: FailureDiagnostics }
  | null;

type Status = 'loading' | 'ready' | 'empty' | 'error';

const NUDGE = 6;

/** Supports the boundary (check), weakens it (warning) or just informs (info). */
function ReasonIcon({ tone }: { tone: 1 | 0 | -1 }) {
  const Icon = tone > 0 ? Check : tone < 0 ? TriangleAlert : Info;
  const color = tone > 0 ? 'var(--oe-success)' : tone < 0 ? 'var(--oe-warning)' : undefined;
  return <Icon size={13} strokeWidth={2.25} aria-hidden className={`mt-[1px] shrink-0 ${tone === 0 ? 'text-content-tertiary' : ''}`} style={color ? { color } : undefined} />;
}

function prefersReducedMotion(): boolean {
  return typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
}

export function OneClickLayer(props: OneClickLayerProps) {
  const { pdfDoc, pageNumber, zoom, cssWidth, cssHeight, scale, existingIds } = props;
  const { t } = useTranslation();
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [status, setStatus] = useState<Status>('loading');
  const [hover, setHover] = useState<Hover>(null);
  const [cursor, setCursor] = useState<{ x: number; y: number } | null>(null);
  const [closeGaps, setCloseGaps] = useState(true);
  const [busyAll, setBusyAll] = useState(false);
  const [, bump] = useState(0);
  const [thin, setThin] = useState(false);
  const engineRef = useRef<OneClickApi | null>(null);
  const posRef = useRef<{ x: number; y: number } | null>(null);
  const added = useRef(new Map<string, string>());
  const revealStart = useRef(0);
  const propsRef = useRef(props);
  propsRef.current = props;

  const upm = unitsPerMetre(scale);

  // Build the engine for this page and scale.
  useEffect(() => {
    let dead = false;
    let api: OneClickApi | null = null;
    setStatus('loading');
    setHover(null);
    engineRef.current = null;
    (async () => {
      try {
        if (!pdfDoc) return;
        const page = await pdfDoc.getPage(pageNumber);
        const sheet = await loadVectorSheet(page);
        if (dead) return;
        if (sheet.count < 8) {
          setStatus('empty');
          return;
        }
        setThin(sheet.truncated);
        api = await createOneClick(sheet.data, { unitsPerMetre: upm });
        if (dead) {
          api.dispose();
          return;
        }
        engineRef.current = api;
        setStatus('ready');
      } catch {
        if (!dead) setStatus('error');
      }
    })();
    return () => {
      dead = true;
      api?.dispose();
      engineRef.current = null;
    };
  }, [pdfDoc, pageNumber, upm]);

  // Latest-wins hover query.
  const busy = useRef(false);
  const dirty = useRef(false);
  const query = useCallback(async () => {
    if (busy.current) {
      dirty.current = true;
      return;
    }
    busy.current = true;
    try {
      do {
        dirty.current = false;
        const eng = engineRef.current;
        const p = posRef.current;
        if (!eng || !p) break;
        const r = await eng.roomAt(p.x, p.y, { closeGaps });
        if (dirty.current) continue;
        if (r.ok) {
          setHover({ kind: 'room', room: r.room });
        } else if (r.diag.reason === 'is_wall' && r.diag.wall) {
          setHover({ kind: 'wall', wall: r.diag.wall });
        } else {
          setHover({ kind: 'fail', diag: r.diag });
        }
      } while (dirty.current);
    } catch {
      setHover(null);
    } finally {
      busy.current = false;
    }
  }, [closeGaps]);

  useEffect(() => {
    if (status === 'ready' && posRef.current) void query();
  }, [status, closeGaps, query]);

  const hoverKey = hover?.kind === 'room' ? hover.room.key : hover?.kind === 'wall' ? 'w' : hover?.kind === 'fail' ? 'f' : '';
  useEffect(() => {
    revealStart.current = performance.now();
  }, [hoverKey]);

  // Painting. Animates only while the fill reveals or open ends pulse.
  const pal = useMemo(() => (canvasRef.current ? readPalette(canvasRef.current) : null), [status, hoverKey]);
  useEffect(() => {
    const cv = canvasRef.current;
    if (!cv) return;
    const dpr = window.devicePixelRatio || 1;
    cv.width = Math.max(1, Math.round(cssWidth * dpr));
    cv.height = Math.max(1, Math.round(cssHeight * dpr));
    const ctx = cv.getContext('2d');
    if (!ctx) return;
    const palette = pal ?? readPalette(cv);
    const reduced = prefersReducedMotion();
    let raf = 0;
    const frame = (now: number) => {
      ctx.clearRect(0, 0, cv.width, cv.height);
      const t0 = reduced ? 1 : easeOutCubic((now - revealStart.current) / 160);
      let more = t0 < 1;
      if (hover?.kind === 'room') paintRoom(ctx, { room: hover.room, t: t0, strong: true }, zoom, dpr, palette);
      else if (hover?.kind === 'wall') paintWall(ctx, hover.wall, zoom, dpr, palette);
      else if (hover?.kind === 'fail') {
        const phase = reduced ? 0 : (Math.sin(now / 260) + 1) / 2;
        paintOpenEnds(ctx, hover.diag.openEnds, zoom, dpr, palette, phase);
        more = more || !reduced;
      }
      if (more) raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, [hover, zoom, cssWidth, cssHeight, pal]);

  const toViewer = (e: { clientX: number; clientY: number }) => {
    const r = canvasRef.current!.getBoundingClientRect();
    return { x: (e.clientX - r.left) / zoom, y: (e.clientY - r.top) / zoom, sx: e.clientX - r.left, sy: e.clientY - r.top };
  };

  const onMove = (e: React.PointerEvent) => {
    const p = toViewer(e);
    posRef.current = { x: p.x, y: p.y };
    setCursor({ x: p.sx, y: p.sy });
    if (status === 'ready') void query();
  };

  const commit = useCallback(() => {
    const h = hover;
    if (!h) return;
    if (h.kind === 'room') {
      const prev = added.current.get(h.room.key);
      if (prev && propsRef.current.existingIds.has(prev)) return;
      const id = propsRef.current.onCommitRoom(h.room);
      if (id) {
        added.current.set(h.room.key, id);
        bump((n) => n + 1);
      }
    } else if (h.kind === 'wall') {
      propsRef.current.onCommitWall(h.wall);
    }
  }, [hover]);

  const proposeAll = useCallback(async () => {
    const eng = engineRef.current;
    if (!eng || busyAll) return;
    setBusyAll(true);
    try {
      const rooms = (await eng.allRooms({ closeGaps })).filter((r) => {
        const prev = added.current.get(r.key);
        return !(prev && propsRef.current.existingIds.has(prev));
      });
      if (rooms.length) propsRef.current.onCommitAll(rooms);
    } finally {
      setBusyAll(false);
    }
  }, [busyAll, closeGaps]);

  // Keyboard first. Capture phase so the viewer's one-letter tool shortcuts stay out of the way.
  // Layout effect: Enter must commit the preview already in the DOM, not the one before it.
  useLayoutEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)) return;
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const k = e.key;
      const eat = () => {
        e.preventDefault();
        e.stopPropagation();
      };
      if (k === 'Escape') {
        eat();
        propsRef.current.onExit();
      } else if (k === 'Enter' || k === ' ') {
        eat();
        commit();
      } else if (k === 'g' || k === 'G') {
        eat();
        setCloseGaps((v) => !v);
      } else if ((k === 'A' || k === 'a') && e.shiftKey) {
        eat();
        void proposeAll();
      } else if (k.startsWith('Arrow')) {
        eat();
        const step = (e.shiftKey ? NUDGE * 5 : NUDGE) / propsRef.current.zoom;
        const cur = posRef.current ?? { x: propsRef.current.cssWidth / propsRef.current.zoom / 2, y: propsRef.current.cssHeight / propsRef.current.zoom / 2 };
        const nx = cur.x + (k === 'ArrowRight' ? step : k === 'ArrowLeft' ? -step : 0);
        const ny = cur.y + (k === 'ArrowDown' ? step : k === 'ArrowUp' ? -step : 0);
        posRef.current = { x: nx, y: ny };
        setCursor({ x: nx * propsRef.current.zoom, y: ny * propsRef.current.zoom });
        void query();
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [commit, proposeAll, query]);

  const room = hover?.kind === 'room' ? hover.room : null;
  const already = room ? ((id) => !!id && existingIds.has(id))(added.current.get(room.key)) : false;
  const band = room ? confidenceBand(room.confidence) : 'unknown';
  const bandColor = band === 'high' ? 'var(--oe-success)' : band === 'medium' ? 'var(--oe-warning)' : 'var(--oe-error)';

  const r = (code: ReasonCode, params?: Record<string, number>) => {
    const pl = REASON_PLURAL[code];
    const base = `takeoff_oneclick.reason.${code}`;
    return pl
      ? t(base, { defaultValue_one: pl.one, defaultValue_other: pl.other, ...reasonParams(params) })
      : t(base, { defaultValue: REASON_TEXT[code] ?? code, ...reasonParams(params) });
  };

  return (
    <div
      className="absolute left-0 top-0 flex flex-col justify-end"
      style={{ width: cssWidth, height: cssHeight, pointerEvents: 'none' }}
      data-testid="oneclick-layer"
    >
      <canvas
        ref={canvasRef}
        className="absolute left-0 top-0"
        style={{ width: cssWidth, height: cssHeight, cursor: status === 'ready' ? 'crosshair' : 'progress', pointerEvents: 'auto', touchAction: 'none' }}
        onPointerMove={onMove}
        onPointerLeave={() => {
          posRef.current = null;
          setHover(null);
          setCursor(null);
        }}
        onClick={(e) => {
          if (e.button !== 0) return;
          const p = toViewer(e);
          posRef.current = { x: p.x, y: p.y };
          commit();
        }}
        aria-label={t('takeoff_oneclick.canvas_label', { defaultValue: 'One-click room detection' })}
      />

      {cursor && hover && (
        <div
          role="status"
          aria-live="polite"
          className="pointer-events-none absolute z-20 w-[17rem] max-w-[80vw] rounded-xl border border-border-light bg-surface-elevated/95 p-3 text-xs shadow-lg backdrop-blur-md motion-safe:transition-opacity"
          style={{ left: Math.min(cursor.x + 16, Math.max(8, cssWidth - 280)), top: Math.min(cursor.y + 16, Math.max(8, cssHeight - 150)) }}
        >
          {room && (
            <>
              <div className="flex items-baseline justify-between gap-3">
                <span className="text-base font-semibold tabular-nums text-content-primary">{props.formatArea(room.area)}</span>
                <span className="flex items-center gap-1.5 text-content-secondary">
                  <span className="inline-block h-2 w-2 rounded-full" style={{ backgroundColor: bandColor }} aria-hidden />
                  <span className="tabular-nums">{Math.round(room.confidence * 100)}%</span>
                  <span className="sr-only">{t(`takeoff_oneclick.band.${band}`, { defaultValue: band })}</span>
                </span>
              </div>
              <ul className="mt-2 space-y-1 text-content-secondary">
                {room.reasons.slice(0, 4).map((rs, i) => (
                  <li key={i} className="flex items-start gap-2 leading-snug">
                    <ReasonIcon tone={rs.tone} />
                    <span className="min-w-0 flex-1">{r(rs.code, rs.params)}</span>
                  </li>
                ))}
              </ul>
              <p className="mt-2 text-content-tertiary">
                {already
                  ? t('takeoff_oneclick.already', { defaultValue: 'Already measured. Ctrl+Z to undo.' })
                  : t('takeoff_oneclick.click_to_add', { defaultValue: 'Click or Enter to add' })}
              </p>
            </>
          )}
          {hover.kind === 'wall' && (
            <p className="text-content-primary">
              {r('clicked_wall')}
              <span className="mt-1 block text-content-secondary">
                {t('takeoff_oneclick.wall_click', { defaultValue: 'Click to add its centreline length.' })}
              </span>
            </p>
          )}
          {hover.kind === 'fail' && (
            <p className="text-content-primary">
              {t(`takeoff_oneclick.fail.${hover.diag.reason}`, { defaultValue: FAIL_TEXT[hover.diag.reason] })}
            </p>
          )}
        </div>
      )}

      <div className="pointer-events-none sticky bottom-3 z-30 mx-auto mb-3 w-fit max-w-[95%]">
        <div className="pointer-events-auto flex flex-wrap items-center gap-x-4 gap-y-1 rounded-full border border-border-light bg-surface-elevated/95 px-4 py-2 text-xs text-content-secondary shadow-md backdrop-blur-md">
          <span className="font-medium text-content-primary">
            {status === 'loading' && t('takeoff_oneclick.loading', { defaultValue: 'Reading the drawing...' })}
            {status === 'ready' && t('takeoff_oneclick.ready', { defaultValue: 'Click inside a room' })}
            {status === 'empty' && t('takeoff_oneclick.empty', { defaultValue: 'No vector linework on this page' })}
            {status === 'error' && t('takeoff_oneclick.error', { defaultValue: 'Could not read this page' })}
          </span>
          {thin && <span className="text-oe-warning">{t('takeoff_oneclick.truncated', { defaultValue: 'Very dense sheet: part of the linework was skipped' })}</span>}
          {upm == null && status === 'ready' && (
            <span className="text-oe-warning">{t('takeoff_oneclick.uncalibrated', { defaultValue: 'Not calibrated: scale estimated' })}</span>
          )}
          <span className="flex items-center gap-3">
            <kbd className="rounded border border-border-light px-1">G</kbd>
            <span>{closeGaps ? t('takeoff_oneclick.doors_closed', { defaultValue: 'doors closed' }) : t('takeoff_oneclick.doors_open', { defaultValue: 'doors open' })}</span>
            <button
              type="button"
              disabled={status !== 'ready' || busyAll}
              onClick={() => void proposeAll()}
              className="rounded-md px-2 py-0.5 font-medium text-oe-blue-text hover:bg-surface-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue disabled:opacity-50"
            >
              {busyAll ? t('takeoff_oneclick.finding', { defaultValue: 'Finding...' }) : t('takeoff_oneclick.all_rooms', { defaultValue: 'All rooms (Shift+A)' })}
            </button>
            <button
              type="button"
              onClick={props.onExit}
              className="rounded-md px-2 py-0.5 hover:bg-surface-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
            >
              {t('takeoff_oneclick.exit', { defaultValue: 'Done (Esc)' })}
            </button>
          </span>
        </div>
      </div>
    </div>
  );
}
