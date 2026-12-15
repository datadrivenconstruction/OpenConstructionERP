/**
 * 5D cost at the 4D scrub date: planned vs earned value counter and a mini
 * S-curve with the cursor. The counter shows the `snapshot-cost` totals for the
 * exact date; the overlay renders nothing when the schedule has no cost data.
 */

import { useEffect, useRef, useState, type RefObject } from 'react';
import { useQuery, keepPreviousData } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { apiGet } from '@/shared/lib/api';
import { getNumberLocale } from '@/stores/usePreferencesStore';
import type { ScheduleSnapshotCost } from '@/features/schedule/api';
import { buildCurveGeometry, cursorIsoDate, type CostCurve } from './cost5dCurve';

export interface Cost5dOverlayProps {
  scheduleId: string | null;
  currentMs: number;
}

const W = 240;
const H = 48;

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const id = window.setTimeout(() => setV(value), ms);
    return () => window.clearTimeout(id);
  }, [value, ms]);
  return v;
}

/** Sits just above the timeline strip, whatever height the strip has (a Gantt makes it taller). */
function useLiftAboveScrubber(shown: boolean): { ref: RefObject<HTMLDivElement>; bottom: string } {
  const ref = useRef<HTMLDivElement>(null);
  const [px, setPx] = useState<number | null>(null);
  useEffect(() => {
    const strip = ref.current?.parentElement?.querySelector<HTMLElement>('[data-bim-4d-strip]');
    if (!strip || typeof ResizeObserver === 'undefined') return;
    const measure = () => setPx(strip.offsetHeight);
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(strip);
    return () => ro.disconnect();
  }, [shown]);
  return { ref, bottom: px == null ? '8.75rem' : `${px + 20}px` };
}

export function formatMoney(value: string | number, currency: string): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return '-';
  try {
    return new Intl.NumberFormat(getNumberLocale(), {
      ...(currency ? { style: 'currency', currency } : {}),
      notation: 'compact',
      maximumFractionDigits: 1,
    }).format(n);
  } catch {
    return currency ? `${n.toFixed(0)} ${currency}` : n.toFixed(0);
  }
}

export function Cost5dOverlay({ scheduleId, currentMs }: Cost5dOverlayProps) {
  const { t } = useTranslation();
  const date = useDebounced(cursorIsoDate(currentMs), 200);

  const curveQ = useQuery({
    queryKey: ['bim-5d-cost-curve', scheduleId],
    queryFn: () => apiGet<CostCurve>(`/v2/schedules/${scheduleId}/snapshot-cost/curve`),
    enabled: !!scheduleId,
    staleTime: 60_000,
    retry: false,
  });
  const costQ = useQuery({
    queryKey: ['bim-5d-snapshot-cost', scheduleId, date],
    queryFn: () =>
      apiGet<ScheduleSnapshotCost>(
        `/v2/schedules/${scheduleId}/snapshot-cost?as_of_date=${date}`,
      ),
    enabled: !!scheduleId && !!curveQ.data?.has_cost_data,
    placeholderData: keepPreviousData,
    staleTime: 60_000,
    retry: false,
  });

  const curve = curveQ.data;
  const cost = costQ.data;
  const shown = !!scheduleId && !!curve?.has_cost_data && !!cost?.has_cost_data;
  const lift = useLiftAboveScrubber(shown);
  if (!shown || !curve || !cost) return null;

  const pv = Number(cost.totals.pv);
  const ev = Number(cost.totals.ev);
  const mirror = typeof document !== 'undefined' && document.documentElement.dir === 'rtl';
  const geo = buildCurveGeometry(curve, cost.as_of_date, Math.max(pv, ev), W, H, mirror);
  const currency = cost.currency;

  return (
    <div
      ref={lift.ref}
      style={{ bottom: lift.bottom }}
      className="absolute start-1/2 -translate-x-1/2 z-20 flex items-center gap-3 rounded-xl bg-surface-primary border border-border-light shadow-lg px-3 py-2"
      data-testid="bim-5d-cost-overlay"
      role="group"
      aria-label={t('bim.5d_cost_title', { defaultValue: 'Cost at this date' })}
      onClick={(e) => e.stopPropagation()}
    >
      <dl className="flex flex-col gap-0.5 text-2xs tabular-nums">
        <div className="flex items-baseline gap-2">
          <dt className="text-content-tertiary">{t('bim.5d_cost_planned', { defaultValue: 'Planned' })}</dt>
          <dd className="font-semibold text-content-primary" data-testid="bim-5d-cost-pv">
            {formatMoney(cost.totals.pv, currency)}
          </dd>
        </div>
        <div className="flex items-baseline gap-2">
          <dt className="text-content-tertiary">{t('bim.5d_cost_earned', { defaultValue: 'Earned' })}</dt>
          <dd className="font-semibold text-oe-blue" data-testid="bim-5d-cost-ev">
            {formatMoney(cost.totals.ev, currency)}
          </dd>
        </div>
      </dl>
      {geo && (
        <svg
          width={W}
          height={H}
          viewBox={`0 0 ${W} ${H}`}
          role="img"
          aria-label={t('bim.5d_cost_curve_label', {
            defaultValue: 'Cumulative planned cost, cursor at {{date}}',
            date: cost.as_of_date,
          })}
          data-testid="bim-5d-cost-curve"
        >
          <polyline
            points={geo.planned}
            fill="none"
            stroke="var(--oe-text-tertiary)"
            strokeWidth="1.5"
            strokeLinejoin="round"
          />
          <line
            x1={geo.cursorX}
            x2={geo.cursorX}
            y1={0}
            y2={H}
            stroke="var(--oe-blue)"
            strokeWidth="1"
            strokeDasharray="2 2"
          />
          <circle cx={geo.cursorX} cy={geo.yOf(pv)} r="3" fill="var(--oe-text-tertiary)" />
          <circle cx={geo.cursorX} cy={geo.yOf(ev)} r="3" fill="var(--oe-blue)" />
        </svg>
      )}
    </div>
  );
}
