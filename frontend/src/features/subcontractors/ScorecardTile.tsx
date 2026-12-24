// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Performance scorecard tile — four sparkline-style dials (Safety,
 * Quality, Schedule, Cost) + an overall score with a trend arrow vs
 * the immediately previous rating period.
 *
 * Backed by GET /api/v1/subcontractors/ratings/?subcontractor_id=...
 * The endpoint already returns rows ordered newest-first (period DESC)
 * — we read index 0 for "current" and index 1 for "prior" to compute
 * the delta arrow.
 *
 * Score domain: 0..100 (matches the SubcontractorRating Numeric(5,2)
 * column). A missing prior period renders the dials without a delta
 * indicator — the user sees the absolute score but no "vs last" yet.
 *
 * Renders inside the DetailDrawer "Ratings" tab as a header band
 * above the existing per-period table. Total component LOC ~120.
 */

import clsx from 'clsx';
import { useTranslation } from 'react-i18next';
import { Shield, ClipboardCheck, CalendarClock, Coins, TrendingUp, TrendingDown, Minus } from 'lucide-react';
import type { Rating } from './api';
import { fmtFixed } from '@/shared/lib/formatters';

interface ScorecardTileProps {
  ratings: Rating[];
}

function toNum(v: number | string | null | undefined): number {
  if (v === null || v === undefined) return 0;
  return typeof v === 'number' ? v : Number(v) || 0;
}

/**
 * Map a 0..100 score to a Tailwind colour token. We use the same
 * thresholds as a typical subcontractor prequalification platform scorecard
 * so PM users see a familiar palette.
 *
 * >= 80 green, >= 60 amber, < 60 red.
 */
function colorFor(score: number): { bar: string; text: string; ring: string } {
  if (score >= 80) {
    return {
      bar: 'bg-semantic-success',
      text: 'text-semantic-success',
      ring: 'ring-semantic-success/30',
    };
  }
  if (score >= 60) {
    return {
      bar: 'bg-semantic-warning',
      text: 'text-semantic-warning',
      ring: 'ring-semantic-warning/30',
    };
  }
  return {
    bar: 'bg-semantic-error',
    text: 'text-semantic-error',
    ring: 'ring-semantic-error/30',
  };
}

interface DialProps {
  label: string;
  value: number;
  prior: number | null;
  icon: React.ElementType;
}

/**
 * Single 4-segment dial. Visual: rounded horizontal bar filled to
 * value%, with the numeric score + trend chip beneath. Compact (~60px
 * height per dial) so all four fit on a phone-width screen.
 */
function Dial({ label, value, prior, icon: Icon }: DialProps) {
  const { t } = useTranslation();
  const v = Math.max(0, Math.min(100, value));
  const cls = colorFor(v);
  // Trend delta in absolute points (0..100 domain) — easier for PMs
  // to read than a percentage of a percentage. Threshold of ±1 avoids
  // noise from rounding inside the rating computation.
  const delta = prior !== null ? Math.round(v - prior) : null;
  return (
    <div
      className={clsx(
        'rounded-lg ring-1 ring-inset p-2 bg-surface-primary',
        cls.ring,
      )}
    >
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-1.5">
          <Icon size={12} className={cls.text} />
          <span className="text-2xs font-medium uppercase tracking-wide text-content-secondary">
            {label}
          </span>
        </div>
        {delta !== null && delta !== 0 && (
          <span
            className={clsx(
              'inline-flex items-center gap-0.5 text-2xs font-semibold tabular-nums',
              delta > 0
                ? 'text-semantic-success'
                : 'text-semantic-error',
            )}
            aria-label={t('subcontractors.scorecard_delta_aria', {
              defaultValue: '{{delta}} vs prior period',
              delta: delta > 0 ? `+${delta}` : String(delta),
            })}
          >
            {delta > 0 ? <TrendingUp size={10} /> : <TrendingDown size={10} />}
            {delta > 0 ? `+${delta}` : delta}
          </span>
        )}
        {delta === 0 && (
          <Minus size={10} className="text-content-tertiary" aria-label={t('subcontractors.scorecard_no_change', { defaultValue: 'No change' })} />
        )}
      </div>
      <p className={clsx('mt-1 text-base font-semibold tabular-nums', cls.text)}>
        {fmtFixed(v, 0)}
        <span className="ml-0.5 text-xs font-normal text-content-tertiary">
          /100
        </span>
      </p>
      <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-surface-secondary">
        <div
          className={clsx('h-full rounded-full transition-[width]', cls.bar)}
          style={{ width: `${v}%` }}
          role="progressbar"
          aria-valuenow={v}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label={t('subcontractors.scorecard_bar_aria', {
            defaultValue: '{{label}} score {{value}} out of 100',
            label,
            value: v,
          })}
        />
      </div>
    </div>
  );
}

/**
 * Empty-state copy when no rating periods have been recorded. Stays
 * inside the same card frame so the layout doesn't jump when the
 * first rating lands.
 */
function ScorecardEmpty() {
  const { t } = useTranslation();
  return (
    <div className="rounded-lg border border-dashed border-border-light bg-surface-secondary p-4 text-center">
      <p className="text-xs text-content-tertiary">
        {t('subcontractors.scorecard_empty', {
          defaultValue:
            'No performance ratings recorded yet. Once monthly rollups exist, the four-dial scorecard appears here.',
        })}
      </p>
    </div>
  );
}

// Subset of Rating keys that are numeric score columns — typed this way
// so the dial config below can index into current/prior without
// dragging the dict-typed ``basis`` column through ``toNum``.
type ScoreField =
  | 'hse_score'
  | 'quality_score'
  | 'schedule_score'
  | 'cost_score';

export function ScorecardTile({ ratings }: ScorecardTileProps) {
  const { t } = useTranslation();
  if (!ratings || ratings.length === 0) {
    return <ScorecardEmpty />;
  }
  const current = ratings[0];
  const prior = ratings[1] ?? null;
  // Defensive narrow — the guard above already proves this, but TS
  // needs an explicit ``if (!current)`` for the conditional access
  // checks (noUncheckedIndexedAccess).
  if (!current) {
    return <ScorecardEmpty />;
  }
  const dials: Array<{ label: string; field: ScoreField; icon: React.ElementType }> = [
    {
      label: t('subcontractors.hse', { defaultValue: 'Safety' }),
      field: 'hse_score',
      icon: Shield,
    },
    {
      label: t('subcontractors.quality', { defaultValue: 'Quality' }),
      field: 'quality_score',
      icon: ClipboardCheck,
    },
    {
      label: t('subcontractors.schedule', { defaultValue: 'Schedule' }),
      field: 'schedule_score',
      icon: CalendarClock,
    },
    {
      label: t('subcontractors.cost', { defaultValue: 'Cost' }),
      field: 'cost_score',
      icon: Coins,
    },
  ];
  const overall = toNum(current.overall_score);
  const overallPrior = prior ? toNum(prior.overall_score) : null;
  const overallCls = colorFor(overall);
  const overallDelta =
    overallPrior !== null ? Math.round(overall - overallPrior) : null;

  return (
    <section
      aria-label={t('subcontractors.scorecard_aria', {
        defaultValue: 'Performance scorecard',
      })}
      className="space-y-2"
    >
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="oe-overline">
          {t('subcontractors.scorecard_title', {
            defaultValue: 'Performance - current period',
          })}
        </h3>
        <span className="text-2xs text-content-tertiary font-mono">
          {current.period}
          {prior ? ` · vs ${prior.period}` : ''}
        </span>
      </div>
      <div className="rounded-lg ring-1 ring-inset ring-border-light bg-surface-primary p-3 flex items-center justify-between gap-3">
        <div>
          <p className="text-2xs uppercase tracking-wide text-content-tertiary">
            {t('subcontractors.overall', { defaultValue: 'Overall' })}
          </p>
          <p
            className={clsx(
              'mt-0.5 text-2xl font-semibold tabular-nums',
              overallCls.text,
            )}
          >
            {fmtFixed(overall, 0)}
            <span className="ml-1 text-sm font-normal text-content-tertiary">
              /100
            </span>
          </p>
        </div>
        {overallDelta !== null && overallDelta !== 0 && (
          <span
            className={clsx(
              'inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ring-inset tabular-nums',
              overallDelta > 0
                ? 'bg-semantic-success-bg text-semantic-success ring-semantic-success/30'
                : 'bg-semantic-error-bg text-semantic-error ring-semantic-error/30',
            )}
          >
            {overallDelta > 0 ? <TrendingUp size={12} /> : <TrendingDown size={12} />}
            {overallDelta > 0 ? `+${overallDelta}` : overallDelta}{' '}
            {t('subcontractors.scorecard_vs_prior', {
              defaultValue: 'vs prior',
            })}
          </span>
        )}
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {dials.map((d) => (
          <Dial
            key={d.field}
            label={d.label}
            value={toNum(current[d.field])}
            prior={prior ? toNum(prior[d.field]) : null}
            icon={d.icon}
          />
        ))}
      </div>
    </section>
  );
}
