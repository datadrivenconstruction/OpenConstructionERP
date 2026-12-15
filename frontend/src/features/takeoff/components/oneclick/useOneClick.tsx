// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Thin integration of the one-click layer into the takeoff viewer: owns the
 * on/off state, maps proposals to measurements and records them on the
 * viewer's own undo stack. The viewer only mounts `layer` and `menuItem`.
 */

import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ScanLine } from 'lucide-react';
import type { Measurement, UndoOperation } from '../../lib/takeoff-types';
import type { VectorPageSource } from '../../lib/vector/sheet';
import { isOneClickEnabled, roomToMeasurements, wallToMeasurement, type ConvertCtx, type ScaleLike } from '../../lib/oneclick/convert';
import type { RoomProposal, WallProposal } from '../../lib/oneclick/types';
import { OneClickLayer } from './OneClickLayer';

export interface UseOneClickArgs {
  pdfDoc: { getPage(n: number): Promise<VectorPageSource> } | null;
  page: number;
  zoom: number;
  /** Page size in viewer units, null before the first render. */
  pageSize: { width: number; height: number } | null;
  scale: ScaleLike;
  group: string;
  measurements: readonly Measurement[];
  setMeasurements: (fn: (prev: Measurement[]) => Measurement[]) => void;
  pushUndo: (op: UndoOperation) => void;
  nextAnnotation: (type: string) => string;
  format: (value: number, unit: string) => string;
  toast: (kind: 'success' | 'info', title: string, message?: string) => void;
  /** Called when the mode turns on, so the viewer can drop its own tool. */
  onEnter: () => void;
  /** Return true to refuse turning the mode on (e.g. the page has no calibrated scale). */
  blocked?: () => boolean;
}

export interface OneClickMount {
  enabled: boolean;
  on: boolean;
  toggle: () => void;
  layer: ReactNode;
  menuItem: ReactNode;
}

let counter = 0;
const newId = () => `oc_${Date.now()}_${++counter}`;

export function useOneClick(a: UseOneClickArgs): OneClickMount {
  const { t } = useTranslation();
  const enabled = isOneClickEnabled();
  const [on, setOn] = useState(false);
  const { onEnter } = a;

  const { blocked } = a;
  const toggle = useCallback(() => {
    if (!on && blocked?.()) return;
    setOn((v) => {
      if (!v) onEnter();
      return !v;
    });
  }, [on, onEnter, blocked]);

  // Q toggles the mode; the layer itself handles everything while it is open.
  useEffect(() => {
    if (!enabled) return;
    const h = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() !== 'q' || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return;
      const el = e.target as HTMLElement | null;
      if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)) return;
      e.preventDefault();
      toggle();
    };
    window.addEventListener('keydown', h);
    return () => window.removeEventListener('keydown', h);
  }, [enabled, toggle]);

  const existingIds = useMemo(() => new Set(a.measurements.map((m) => m.id)), [a.measurements]);

  const ctx = useCallback(
    (type: string, suggested: boolean): ConvertCtx => ({
      scale: a.scale, page: a.page, group: a.group, newId, suggested, format: a.format,
      annotation: a.nextAnnotation(type),
    }),
    [a.scale, a.page, a.group, a.format, a.nextAnnotation],
  );

  const addRoom = useCallback(
    (room: RoomProposal): string | null => {
      const { room: m, deductions } = roomToMeasurements(room, ctx('area', false));
      const all = [m, ...deductions];
      a.pushUndo({ kind: 'add_measurements', measurements: all });
      a.setMeasurements((prev) => [...prev, ...all]);
      return m.id;
    },
    [a, ctx],
  );

  const addWall = useCallback(
    (w: WallProposal): string | null => {
      const m = wallToMeasurement(w, ctx('distance', false));
      a.pushUndo({ kind: 'add_measurements', measurements: [m] });
      a.setMeasurements((prev) => [...prev, m]);
      return m.id;
    },
    [a, ctx],
  );

  const addAll = useCallback(
    (rooms: RoomProposal[]) => {
      const all: Measurement[] = [];
      for (const r of rooms) {
        const { room: m, deductions } = roomToMeasurements(r, ctx('area', true));
        all.push(m, ...deductions);
      }
      a.pushUndo({ kind: 'add_measurements', measurements: all });
      a.setMeasurements((prev) => [...prev, ...all]);
      a.toast(
        'success',
        t('takeoff_oneclick.all_added', { defaultValue: '{{n}} rooms proposed', n: rooms.length }),
        t('takeoff_oneclick.all_added_hint', { defaultValue: 'Review each one, accept or dismiss. Ctrl+Z removes them all.' }),
      );
    },
    [a, ctx, t],
  );

  const layer =
    enabled && on && a.pageSize ? (
      <OneClickLayer
        pdfDoc={a.pdfDoc}
        pageNumber={a.page}
        zoom={a.zoom}
        cssWidth={Math.round(a.pageSize.width * a.zoom)}
        cssHeight={Math.round(a.pageSize.height * a.zoom)}
        scale={a.scale}
        formatArea={(v) => a.format(a.scale.pixelsPerUnit > 0 ? v / (a.scale.pixelsPerUnit * a.scale.pixelsPerUnit) : 0, `${a.scale.unitLabel}\u00B2`) || t('takeoff_oneclick.calibrate', { defaultValue: 'calibrate for value' })}
        existingIds={existingIds}
        onCommitRoom={addRoom}
        onCommitWall={addWall}
        onCommitAll={addAll}
        onExit={() => setOn(false)}
      />
    ) : null;

  const menuItem = enabled ? (
    <button
      type="button"
      onClick={(e) => {
        const d = e.currentTarget.closest('details');
        d?.removeAttribute('open');
        toggle();
      }}
      className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm hover:bg-surface-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
      data-testid="oneclick-button"
      aria-pressed={on}
    >
      <ScanLine size={14} className="text-oe-blue" />
      <span className="min-w-0 flex-1">
        <span className="block">{t('takeoff_oneclick.menu', { defaultValue: 'Room by click' })} (Q)</span>
        <span className="block text-xs text-content-tertiary">
          {t('takeoff_oneclick.menu_hint', { defaultValue: 'Click inside a room to measure its exact outline' })}
        </span>
      </span>
    </button>
  ) : null;

  return { enabled, on, toggle, layer, menuItem };
}
