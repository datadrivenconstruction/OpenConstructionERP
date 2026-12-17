// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Loads the vector geometry of the current page (worker) and exposes a
 * synchronous `resolve` for pointer handlers. Preferences (on/off, enabled snap
 * kinds) persist in localStorage.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { loadVectorSheet, type VectorPageSource, type VectorSheet } from '../lib/vector/sheet';
import { VECTOR_SNAP_SCREEN_PX } from '../lib/vector/snap';
import type { SnapHit, SnapKind } from '../lib/vector/types';

export const ALL_SNAP_KINDS: readonly SnapKind[] = ['endpoint', 'intersection', 'midpoint', 'perpendicular', 'nearest'];
const PREFS_STORAGE_NAME = 'oe.takeoff.vectorSnap.v1';
const HINT_KEY = 'oe.takeoff.vectorSnap.hint.v1';

export interface VectorSnapPrefs {
  enabled: boolean;
  kinds: SnapKind[];
}

function readPrefs(): VectorSnapPrefs {
  try {
    const raw = typeof localStorage !== 'undefined' ? localStorage.getItem(PREFS_STORAGE_NAME) : null;
    if (raw) {
      const p = JSON.parse(raw) as Partial<VectorSnapPrefs>;
      const kinds = (p.kinds ?? []).filter((k): k is SnapKind => (ALL_SNAP_KINDS as readonly string[]).includes(k));
      return { enabled: p.enabled !== false, kinds: kinds.length ? kinds : [...ALL_SNAP_KINDS] };
    }
  } catch {
    /* ignore corrupt prefs */
  }
  return { enabled: true, kinds: [...ALL_SNAP_KINDS] };
}

export type VectorSnapStatus = 'off' | 'loading' | 'ready' | 'empty' | 'error';

export interface UseVectorSnap {
  prefs: VectorSnapPrefs;
  status: VectorSnapStatus;
  sheet: VectorSheet | null;
  setEnabled: (on: boolean) => void;
  toggleKind: (k: SnapKind) => void;
  /** Snap for a cursor in viewer units, or null. Never throws. */
  resolve: (cursor: { x: number; y: number }, zoom: number, anchor?: { x: number; y: number } | null) => SnapHit | null;
  /** True until the one-time onboarding hint has been shown. */
  hintPending: boolean;
  dismissHint: () => void;
}

export interface PdfDocLike {
  getPage(n: number): Promise<VectorPageSource>;
}

/** Vector sheet of one page, loaded on demand (worker); shared by snap and scale analysis. */
export function useVectorSheet(
  doc: PdfDocLike | null,
  pageNumber: number,
  wanted: boolean,
): { sheet: VectorSheet | null; status: 'idle' | 'loading' | 'ready' | 'empty' | 'error' } {
  type SheetState = { sheet: VectorSheet | null; status: 'idle' | 'loading' | 'ready' | 'empty' | 'error'; page: number | null };
  const [state, setState] = useState<SheetState>({ sheet: null, status: 'idle', page: null });
  useEffect(() => {
    if (!doc || !wanted) return;
    let cancelled = false;
    setState((p) => (p.status === 'loading' && p.page === pageNumber ? p : { sheet: null, status: 'loading', page: pageNumber }));
    doc
      .getPage(pageNumber)
      .then((pg) => loadVectorSheet(pg))
      .then((s) => {
        if (!cancelled) setState({ sheet: s, status: s.count > 0 ? 'ready' : 'empty', page: pageNumber });
      })
      .catch(() => {
        if (!cancelled) setState({ sheet: null, status: 'error', page: pageNumber });
      });
    return () => {
      cancelled = true;
    };
  }, [doc, pageNumber, wanted]);
  // On a page switch the previous page's sheet is still in state for one render;
  // never hand it out for the new page (the scale analysis would mix two sheets).
  if (state.status !== 'idle' && state.page !== pageNumber) return { sheet: null, status: 'loading' };
  return { sheet: state.sheet, status: state.status };
}

export function useVectorSnap(doc: PdfDocLike | null, pageNumber: number, active: boolean): UseVectorSnap {
  const [prefs, setPrefs] = useState<VectorSnapPrefs>(readPrefs);
  const wanted = active && prefs.enabled;
  const { sheet, status: loadStatus } = useVectorSheet(doc, pageNumber, wanted);
  const status: VectorSnapStatus = !wanted ? 'off' : loadStatus === 'idle' ? 'loading' : loadStatus;
  const [hintPending, setHintPending] = useState(() => {
    try {
      return typeof localStorage !== 'undefined' && !localStorage.getItem(HINT_KEY);
    } catch {
      return false;
    }
  });

  const persist = useCallback((next: VectorSnapPrefs) => {
    setPrefs(next);
    try {
      localStorage.setItem(PREFS_STORAGE_NAME, JSON.stringify(next));
    } catch {
      /* private mode */
    }
  }, []);

  const kindSet = useMemo(() => new Set(prefs.kinds), [prefs.kinds]);
  const ref = useRef({ sheet, kindSet, ok: false });
  ref.current = { sheet, kindSet, ok: status === 'ready' };

  const resolve = useCallback<UseVectorSnap['resolve']>((cursor, zoom, anchor) => {
    const { sheet: s, kindSet: ks, ok } = ref.current;
    if (!ok || !s || !(zoom > 0)) return null;
    try {
      return s.snap(cursor, { radius: VECTOR_SNAP_SCREEN_PX / zoom, kinds: ks, anchor: anchor ?? null });
    } catch {
      return null;
    }
  }, []);

  return {
    prefs,
    status,
    sheet,
    setEnabled: (on) => persist({ ...prefs, enabled: on }),
    toggleKind: (k) => {
      const has = prefs.kinds.includes(k);
      const kinds = has ? prefs.kinds.filter((x) => x !== k) : [...prefs.kinds, k];
      persist({ ...prefs, kinds: kinds.length ? kinds : prefs.kinds });
    },
    resolve,
    hintPending,
    dismissHint: () => {
      setHintPending(false);
      try {
        localStorage.setItem(HINT_KEY, '1');
      } catch {
        /* ignore */
      }
    },
  };
}
