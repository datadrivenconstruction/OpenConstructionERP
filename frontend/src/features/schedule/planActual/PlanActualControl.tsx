// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Plan / Actual / Variance switch for the 4D scene plus the critical-path toggle,
 * and the legend that explains the colours currently painted.
 */
import { useTranslation } from 'react-i18next';
import { Flame } from 'lucide-react';
import clsx from 'clsx';
import { PLAN_ACTUAL_HEX, countByState, type PlanActualActivity, type PlanActualMode } from './colors';

const MODES: PlanActualMode[] = ['off', 'plan', 'actual', 'variance'];

export interface PlanActualControlProps {
  mode: PlanActualMode;
  onModeChange: (mode: PlanActualMode) => void;
  critical: boolean;
  onCriticalChange: (on: boolean) => void;
  /** False until a critical path has been calculated for the schedule. */
  hasCpm: boolean;
  className?: string;
}

export function PlanActualControl({ mode, onModeChange, critical, onCriticalChange, hasCpm, className }: PlanActualControlProps) {
  const { t } = useTranslation();
  const label = (m: PlanActualMode) =>
    m === 'off'
      ? t('common.off', { defaultValue: 'Off' })
      : m === 'plan'
        ? t('bim.plan_actual.plan', { defaultValue: 'Plan' })
        : m === 'actual'
          ? t('bim.plan_actual.actual', { defaultValue: 'Actual' })
          : t('bim.plan_actual.variance', { defaultValue: 'Variance' });
  return (
    <div className={clsx('flex shrink-0 items-center gap-1', className)} data-testid="plan-actual-control">
      <div
        role="radiogroup"
        aria-label={t('bim.plan_actual.label', { defaultValue: 'Plan vs actual' })}
        className="inline-flex h-7 items-center gap-0.5 rounded-lg border border-border bg-surface-primary p-0.5"
      >
        {MODES.map((m) => (
          <button
            key={m}
            type="button"
            role="radio"
            aria-checked={mode === m}
            onClick={() => onModeChange(m)}
            data-testid={`plan-actual-mode-${m}`}
            className={clsx(
              'h-6 rounded-md px-2 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue motion-reduce:transition-none',
              mode === m ? 'bg-oe-blue-subtle text-oe-blue-text' : 'text-content-secondary hover:bg-surface-secondary',
            )}
          >
            {label(m)}
          </button>
        ))}
      </div>
      <button
        type="button"
        aria-pressed={critical}
        disabled={!hasCpm}
        title={hasCpm ? undefined : t('bim.plan_actual.no_cpm', { defaultValue: 'Calculate the critical path in the schedule first' })}
        onClick={() => onCriticalChange(!critical)}
        data-testid="plan-actual-critical"
        className={clsx(
          'flex h-7 items-center gap-1.5 rounded-lg px-2.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue disabled:cursor-not-allowed disabled:opacity-50 motion-reduce:transition-none',
          critical ? 'bg-oe-blue-subtle text-oe-blue-text' : 'text-content-secondary hover:bg-surface-secondary',
        )}
      >
        <Flame className="h-3.5 w-3.5" aria-hidden />
        {t('bim.plan_actual.critical', { defaultValue: 'Critical path' })}
      </button>
    </div>
  );
}

export interface PlanActualLegendProps {
  mode: PlanActualMode;
  critical: boolean;
  activities: readonly PlanActualActivity[];
  className?: string;
}

export function PlanActualLegend({ mode, critical, activities, className }: PlanActualLegendProps) {
  const { t } = useTranslation();
  const counts = countByState(activities);
  const criticalOpen = activities.filter((a) => a.critical && a.actual_pct < 100).length;
  const rows: { hex: string; text: string; n?: number }[] = [];
  if (mode === 'plan' || mode === 'actual') {
    rows.push(
      { hex: PLAN_ACTUAL_HEX.pending, text: t('bim.install_status_pending', { defaultValue: 'Pending' }) },
      { hex: PLAN_ACTUAL_HEX.inProgress, text: t('bim.install_status_in_progress', { defaultValue: 'In progress' }) },
      { hex: PLAN_ACTUAL_HEX.done, text: t('bim.install_status_installed', { defaultValue: 'Installed' }) },
    );
  } else if (mode === 'variance') {
    rows.push(
      { hex: PLAN_ACTUAL_HEX.late, text: t('bim.plan_actual.behind', { defaultValue: 'Behind plan' }), n: counts.late },
      { hex: PLAN_ACTUAL_HEX.ahead, text: t('bim.plan_actual.ahead', { defaultValue: 'Ahead of plan' }), n: counts.ahead },
      { hex: PLAN_ACTUAL_HEX.onTrack, text: t('bim.plan_actual.on_plan', { defaultValue: 'On plan' }), n: counts.on_track },
    );
  }
  if (critical) {
    rows.push({ hex: PLAN_ACTUAL_HEX.critical, text: t('bim.plan_actual.critical', { defaultValue: 'Critical path' }), n: criticalOpen });
  }
  if (rows.length === 0) return null;
  return (
    <ul
      className={clsx('rounded-lg border border-border bg-surface-elevated px-3 py-2 text-xs text-content-secondary shadow-sm', className)}
      aria-label={t('bim.color_legend', { defaultValue: 'Legend' })}
      data-testid="plan-actual-legend"
    >
      {rows.map((r) => (
        <li key={r.text} className="flex items-center gap-2 py-0.5">
          <span className="h-3 w-3 shrink-0 rounded-sm" style={{ backgroundColor: r.hex }} aria-hidden />
          <span>{r.text}</span>
          {r.n != null && <span className="ms-auto ps-3 tabular-nums text-content-tertiary">{r.n}</span>}
        </li>
      ))}
    </ul>
  );
}
