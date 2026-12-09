// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * GanttStrip — activity bars above the 4D timeline rail.
 *
 * Bars are coloured by their status at the current date, a vertical cursor
 * marks that date, clicking a bar jumps the date and isolates the bar's
 * elements, and selecting elements in the model highlights their bars.
 * Only the rows in view are mounted, so 5k activities stay cheap.
 *
 * Keyboard (strip focused): Up/Down/Home/End move the active bar,
 * Enter/Space activates it, + / - zoom, 0 fits the whole schedule.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Maximize2 } from 'lucide-react';
import type { FourDActivity } from '../4dStatus';
import {
  activitiesForElements,
  barSpan,
  buildGanttRows,
  firstHighlightedIndex,
  fitWindow,
  fracToMs,
  invertElementLinks,
  jumpDateFor,
  msToFrac,
  panWindow,
  visibleRowRange,
  windowAround,
  withStatusAt,
  zoomWindow,
  type GanttRow,
  type GanttStatus,
  type TimeWindow,
} from './ganttModel';

export const GANTT_ROW_H = 16;
const VIEWPORT_H = 80;

export interface GanttStripProps {
  activities: readonly FourDActivity[];
  elementToActivities: ReadonlyMap<string, readonly string[]>;
  startMs: number;
  endMs: number;
  currentMs: number;
  /** Move the date cursor. */
  onSeek: (ms: number) => void;
  /** Ids of elements currently selected in the model. */
  selectedElementIds: readonly string[];
  /** A bar was activated: isolate these elements. */
  onIsolate: (elementIds: string[]) => void;
}

const STATUS_BAR: Record<GanttStatus, string> = {
  not_started: 'bg-surface-tertiary text-content-secondary border border-border-medium',
  in_progress: 'bg-oe-blue text-white border border-oe-blue',
  completed: 'bg-semantic-success text-white border border-semantic-success',
};

const STATUS_KEY: Record<GanttStatus, [string, string]> = {
  not_started: ['bim.4d_status_not_started', 'Planned'],
  in_progress: ['bim.4d_status_in_progress', 'In progress'],
  completed: ['bim.4d_status_completed', 'Done'],
};

function fmtDate(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10);
}

export function GanttStrip({
  activities,
  elementToActivities,
  startMs,
  endMs,
  currentMs,
  onSeek,
  selectedElementIds,
  onIsolate,
}: GanttStripProps) {
  const { t, i18n } = useTranslation();
  const rtl = i18n.dir() === 'rtl';
  const bounds = useMemo(() => fitWindow(startMs, endMs), [startMs, endMs]);
  const [win, setWin] = useState<TimeWindow>(bounds);
  useEffect(() => setWin(bounds), [bounds]);

  const baseRows = useMemo(() => buildGanttRows(activities, startMs), [activities, startMs]);
  const rows = useMemo(() => withStatusAt(baseRows, currentMs), [baseRows, currentMs]);
  const elementsByActivity = useMemo(
    () => invertElementLinks(elementToActivities),
    [elementToActivities],
  );
  const highlighted = useMemo(
    () => activitiesForElements(selectedElementIds, elementToActivities),
    [selectedElementIds, elementToActivities],
  );

  const scrollRef = useRef<HTMLDivElement>(null);
  const trackRef = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [activeIdx, setActiveIdx] = useState(0);
  const { first, last } = visibleRowRange(rows.length, scrollTop, VIEWPORT_H, GANTT_ROW_H);

  const reveal = useCallback((idx: number) => {
    const el = scrollRef.current;
    if (!el) return;
    const top = idx * GANTT_ROW_H;
    if (top < el.scrollTop) el.scrollTop = top;
    else if (top + GANTT_ROW_H > el.scrollTop + VIEWPORT_H) {
      el.scrollTop = top + GANTT_ROW_H - VIEWPORT_H;
    }
    setScrollTop(el.scrollTop);
  }, []);

  // Selecting elements in the model brings their first bar into view.
  const highlightKey = useMemo(() => [...highlighted].sort().join('|'), [highlighted]);
  useEffect(() => {
    const idx = firstHighlightedIndex(rows, highlighted);
    if (idx >= 0) reveal(idx);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [highlightKey]);

  const activate = useCallback(
    (row: GanttRow) => {
      onSeek(jumpDateFor(row));
      const ids = elementsByActivity.get(row.id) ?? [];
      if (ids.length > 0) onIsolate(ids);
      setWin((w) => {
        const from = w.fromMs;
        const to = w.toMs;
        return row.startMs >= from && row.endMs <= to ? w : windowAround(row, bounds);
      });
    },
    [onSeek, onIsolate, elementsByActivity, bounds],
  );

  const pointerFrac = (clientX: number): number => {
    const rect = trackRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0) return 0.5;
    const f = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    return rtl ? 1 - f : f;
  };

  const zoomBy = useCallback(
    (factor: number, anchor: number) => setWin((w) => zoomWindow(w, factor, anchor, bounds)),
    [bounds],
  );

  // Native non-passive listener: React's onWheel is passive, so preventDefault
  // would not stop the page/browser zoom on ctrl+wheel.
  const rtlRef = useRef(rtl);
  rtlRef.current = rtl;
  useEffect(() => {
    const el = trackRef.current;
    if (!el) return;
    const handler = (e: WheelEvent) => {
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        const rect = el.getBoundingClientRect();
        let f = rect.width > 0 ? Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width)) : 0.5;
        if (rtlRef.current) f = 1 - f;
        zoomBy(e.deltaY > 0 ? 1.25 : 0.8, f);
      } else if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        e.preventDefault();
        const d = (e.shiftKey ? e.deltaY : e.deltaX) * (rtlRef.current ? -1 : 1);
        setWin((w) => panWindow(w, (d / 400) * (w.toMs - w.fromMs), bounds));
      }
    };
    el.addEventListener('wheel', handler, { passive: false });
    return () => el.removeEventListener('wheel', handler);
  }, [zoomBy, bounds]);

  const onKeyDown = (e: React.KeyboardEvent) => {
    const n = rows.length;
    const move = (idx: number) => {
      const c = Math.max(0, Math.min(n - 1, idx));
      setActiveIdx(c);
      reveal(c);
    };
    switch (e.key) {
      case 'ArrowDown': move(activeIdx + 1); break;
      case 'ArrowUp': move(activeIdx - 1); break;
      case 'Home': move(0); break;
      case 'End': move(n - 1); break;
      case 'Enter':
      case ' ': {
        const row = rows[Math.min(activeIdx, n - 1)];
        if (row) activate(row);
        break;
      }
      case '+': case '=': zoomBy(0.8, msToFrac(currentMs, win)); break;
      case '-': zoomBy(1.25, msToFrac(currentMs, win)); break;
      case '0': setWin(bounds); break;
      default: return;
    }
    e.preventDefault();
    e.stopPropagation();
  };

  const cursorFrac = msToFrac(currentMs, win);
  const statusLabel = (s: GanttStatus) => t(STATUS_KEY[s][0], { defaultValue: STATUS_KEY[s][1] });
  const isFit = win.fromMs === bounds.fromMs && win.toMs === bounds.toMs;
  const activeId = rows[activeIdx] ? `gantt-bar-${rows[activeIdx]!.id}` : undefined;

  return (
    <div className="flex flex-col gap-1" data-testid="bim-4d-gantt">
      <div className="flex items-center gap-3 text-2xs text-content-tertiary">
        <ul className="flex items-center gap-3 m-0 p-0 list-none">
          {(['not_started', 'in_progress', 'completed'] as const).map((s) => (
            <li key={s} className="inline-flex items-center gap-1">
              <span className={`inline-block h-2 w-3 rounded-sm ${STATUS_BAR[s]}`} aria-hidden="true" />
              {statusLabel(s)}
            </li>
          ))}
        </ul>
        <button
          type="button"
          onClick={() => setWin(bounds)}
          disabled={isFit}
          className="ms-auto inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-content-secondary hover:bg-surface-tertiary disabled:opacity-40 focus:outline-none focus-visible:ring-1 focus-visible:ring-oe-blue"
          aria-label={t('bim.4d_gantt_fit', { defaultValue: 'Zoom to fit schedule' })}
          title={t('bim.4d_gantt_fit', { defaultValue: 'Zoom to fit schedule' })}
          data-testid="bim-4d-gantt-fit"
        >
          <Maximize2 size={11} aria-hidden="true" />
        </button>
      </div>

      <div
        ref={trackRef}
        className="relative rounded-md bg-surface-secondary border border-border-light"
      >
        <div
          ref={scrollRef}
          className="overflow-y-auto overflow-x-hidden focus:outline-none focus-visible:ring-1 focus-visible:ring-oe-blue rounded-md"
          style={{ height: Math.min(VIEWPORT_H, Math.max(rows.length, 1) * GANTT_ROW_H) }}
          role="listbox"
          tabIndex={0}
          aria-label={t('bim.4d_gantt_label', { defaultValue: 'Schedule Gantt chart' })}
          aria-activedescendant={activeId}
          onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}
          onKeyDown={onKeyDown}
          onClick={(e) => {
            if (e.target === e.currentTarget || (e.target as HTMLElement).dataset.ganttBg) {
              onSeek(fracToMs(pointerFrac(e.clientX), win));
            }
          }}
          data-testid="bim-4d-gantt-list"
        >
          <div className="relative" style={{ height: rows.length * GANTT_ROW_H }} data-gantt-bg="1">
            {rows.slice(first, last).map((row, k) => {
              const idx = first + k;
              const span = barSpan(row, win);
              if (!span) return null;
              const hl = highlighted.has(row.id);
              const label = `${row.name}: ${fmtDate(row.startMs)} – ${fmtDate(row.endMs)} (${statusLabel(row.status)})`;
              return (
                <div
                  key={row.id}
                  id={`gantt-bar-${row.id}`}
                  role="option"
                  aria-selected={hl}
                  aria-label={label}
                  title={label}
                  onClick={() => {
                    setActiveIdx(idx);
                    activate(row);
                  }}
                  className={`absolute flex items-center overflow-hidden rounded-sm px-1 text-[10px] leading-none cursor-pointer motion-safe:transition-colors ${STATUS_BAR[row.status]} ${
                    hl ? 'ring-2 ring-offset-1 ring-content-primary z-10' : ''
                  } ${idx === activeIdx ? 'outline outline-1 outline-oe-blue' : ''}`}
                  style={{
                    top: idx * GANTT_ROW_H + 2,
                    height: GANTT_ROW_H - 4,
                    insetInlineStart: `${span.start * 100}%`,
                    inlineSize: `${span.size * 100}%`,
                  }}
                  data-status={row.status}
                  data-testid="bim-4d-gantt-bar"
                >
                  <span className="truncate">{row.name}</span>
                </div>
              );
            })}
          </div>
        </div>
        {cursorFrac >= 0 && cursorFrac <= 1 && (
          <div
            className="absolute inset-y-0 w-px bg-semantic-error pointer-events-none z-20"
            style={{ insetInlineStart: `${cursorFrac * 100}%` }}
            aria-hidden="true"
            data-testid="bim-4d-gantt-cursor"
          />
        )}
      </div>
    </div>
  );
}
