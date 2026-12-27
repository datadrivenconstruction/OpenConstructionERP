// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Plan, actual, hours left and forecast of one assignment, for the table row and the edit form. */
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { fmtPercent, fmtQuantity } from '@/shared/lib/formatters';
import type { AssignmentEffort } from './api';

const signed = (value: number | string, text: string) => (Number(value) > 0 ? `+${text}` : text);

export function EffortSummary({
  planned,
  effort,
}: {
  planned: number | string | null | undefined;
  effort: AssignmentEffort | null | undefined;
}) {
  const { t } = useTranslation();
  if (!effort) return <span className="text-content-tertiary">-</span>;
  const hasPlan = planned !== null && planned !== undefined && String(planned).trim() !== '';
  if (!hasPlan && effort.remaining_h === null && Number(effort.actual_h) === 0) {
    return <span className="text-content-tertiary">-</span>;
  }
  const notEstimated = t('resources.effort_not_estimated', { defaultValue: 'not estimated' });
  const over = effort.warnings.includes('effort_over_plan');
  const hours = (value: number | string) => `${fmtQuantity(value, 2)} h`;

  return (
    <div data-testid="effort-summary" className="text-xs">
      <dl className="grid w-fit grid-cols-[auto_auto] gap-x-2 tabular-nums">
        {hasPlan && (
          <>
            <dt className="text-content-tertiary">{t('costmodel.planned', { defaultValue: 'Planned' })}</dt>
            <dd dir="ltr" className="text-end">{hours(planned)}</dd>
          </>
        )}
        <dt className="text-content-tertiary">{t('costmodel.actual', { defaultValue: 'Actual' })}</dt>
        <dd dir="ltr" className="text-end">{hours(effort.actual_h)}</dd>
        <dt className="text-content-tertiary">{t('costmodel.exposure_col_remaining', { defaultValue: 'Remaining' })}</dt>
        {effort.remaining_h === null ? (
          <dd
            className={clsx(
              'text-end',
              effort.warnings.includes('effort_remaining_missing') ? 'text-semantic-warning' : 'text-content-tertiary',
            )}
          >
            {notEstimated}
          </dd>
        ) : (
          <dd dir="ltr" className="text-end">{hours(effort.remaining_h)}</dd>
        )}
        {effort.forecast_h !== null && (
          <>
            <dt className="text-content-tertiary">{t('costmodel.forecast', { defaultValue: 'Forecast' })}</dt>
            <dd dir="ltr" className={clsx('text-end font-medium', over && 'text-semantic-error')}>
              {hours(effort.forecast_h)}
            </dd>
          </>
        )}
      </dl>
      {effort.difference_h !== null && Number(effort.difference_h) !== 0 && (
        <p dir="ltr" className={clsx('tabular-nums', over ? 'text-semantic-error' : 'text-content-secondary')}>
          {signed(effort.difference_h, hours(effort.difference_h))}
          {effort.difference_pct !== null &&
            ` (${signed(effort.difference_pct, fmtPercent(effort.difference_pct))})`}
        </p>
      )}
      {effort.warnings.includes('effort_left_on_completed') && (
        <p className="text-semantic-warning">
          {t('resources.effort_left_on_completed', { defaultValue: 'Completed, but hours are still marked as left.' })}
        </p>
      )}
    </div>
  );
}
