// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Planned billing by month: the payment lines on the schedule dates of the
// BOQ positions they cover. Every figure is the server's.

import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';

import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';
import { getNumberLocale } from '@/stores/usePreferencesStore';
import { getSpendPlan, spendPlanKey } from './sovBreakdownApi';
import { breakdownErrorText } from './sovBreakdownText';

const monthName = (month: string) =>
  new Date(`${month}-01T00:00:00Z`).toLocaleDateString(getNumberLocale(), {
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  });

export function SpendPlanTable({ contractId }: { contractId: string }) {
  const { t } = useTranslation();
  const { data, error } = useQuery({
    queryKey: spendPlanKey(contractId),
    queryFn: () => getSpendPlan(contractId),
  });
  if (error && !data) {
    return (
      <p className="mt-2 text-xs text-semantic-error" role="alert">
        {breakdownErrorText(t, error)}
      </p>
    );
  }
  if (!data?.months) return null;
  const currency = data.currency || undefined;

  return (
    <details className="mt-2" data-testid="spend-plan">
      <summary className="cursor-pointer text-sm font-medium text-content-primary">
        {t('contracts.spend_title', { defaultValue: 'Planned billing by month' })}
      </summary>
      <p className="mt-1 text-xs text-content-secondary">
        {data.months.length > 0
          ? t('contracts.spend_hint', {
              defaultValue:
                'Contract value of the payment lines on the schedule dates of their BOQ positions. It is not your own cost, and payment arrives later, by the payment terms.',
            })
          : t('contracts.spend_empty', {
              defaultValue: 'Link the mapped BOQ positions to schedule activities to see when each month is billed.',
            })}
      </p>
      {data.months.length > 0 && (
        <table className="oe-table-compact mt-1 w-full">
          <thead>
            <tr>
              <th>{t('contracts.spend_month', { defaultValue: 'Month' })}</th>
              <th className="text-end">{t('contracts.spend_planned', { defaultValue: 'Planned' })}</th>
              <th className="text-end">{t('progress.col_cumulative', { defaultValue: 'Cumulative' })}</th>
            </tr>
          </thead>
          <tbody>
            {data.months.map((row) => (
              <tr key={row.month}>
                <td>{monthName(row.month)}</td>
                <td className="text-end">
                  <MoneyDisplay amount={row.planned} currency={currency} />
                </td>
                <td className="text-end">
                  <MoneyDisplay amount={row.cumulative} currency={currency} />
                </td>
              </tr>
            ))}
            {data.undated_lines.length > 0 && (
              <tr>
                <td title={data.undated_lines.join(' ')}>
                  {t('contracts.spend_undated', { defaultValue: 'Without schedule dates' })}
                </td>
                <td className="text-end">
                  <MoneyDisplay amount={data.undated} currency={currency} />
                </td>
                <td className="text-end">
                  <MoneyDisplay amount={data.total} currency={currency} />
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}
    </details>
  );
}
