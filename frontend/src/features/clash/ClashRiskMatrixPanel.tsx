// Interference risk matrix: open clashes ranked against the schedule windows
// of their trades (GET /v1/clash/projects/{pid}/risk-matrix).

import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { Card } from '@/shared/ui/Card';
import { fmtCurrency } from '@/shared/lib/formatters';

import { clashApi, type ClashRiskMatrix } from './api';

export interface ClashRiskMatrixPanelProps {
  projectId: string;
}

export function ClashRiskMatrixPanel({ projectId }: ClashRiskMatrixPanelProps) {
  const { t } = useTranslation();
  const { data, isLoading, isError, refetch } = useQuery<ClashRiskMatrix>({
    queryKey: ['clash', projectId, 'risk-matrix'],
    queryFn: () => clashApi.riskMatrix(projectId),
    enabled: !!projectId,
  });

  if (isLoading) {
    return (
      <div className="p-6 text-content-tertiary" data-testid="clash-risk-loading">
        {t('common.loading', { defaultValue: 'Loading...' })}
      </div>
    );
  }
  if (isError || !data) {
    return (
      <Card className="p-4" data-testid="clash-risk-error">
        <p className="text-sm text-semantic-error">
          {t('clash.risk_matrix.error', { defaultValue: 'Could not load the schedule risk matrix.' })}
        </p>
        <button type="button" className="mt-2 text-sm underline" onClick={() => void refetch()}>
          {t('common.retry', { defaultValue: 'Retry' })}
        </button>
      </Card>
    );
  }
  if (data.items.length === 0) {
    return (
      <Card className="p-4 text-sm text-content-tertiary" data-testid="clash-risk-empty">
        {t('clash.risk_matrix.empty', { defaultValue: 'No open clashes to correlate with the schedule.' })}
      </Card>
    );
  }

  return (
    <Card className="p-4" data-testid="clash-risk-panel">
      <h3 className="mb-3 text-sm font-semibold text-content-primary">
        {t('clash.risk_matrix.title', { defaultValue: 'Schedule risk of open clashes' })}
      </h3>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="text-xs text-content-tertiary">
            <tr>
              <th className="py-1 pr-3">{t('clash.risk_matrix.col_trades', { defaultValue: 'Trades' })}</th>
              <th className="py-1 pr-3">{t('clash.risk_matrix.col_status', { defaultValue: 'Schedule' })}</th>
              <th className="py-1 pr-3 text-right">{t('clash.risk_matrix.col_cost', { defaultValue: 'Cost impact' })}</th>
              <th className="py-1 text-right">{t('clash.risk_matrix.col_score', { defaultValue: 'Risk score' })}</th>
            </tr>
          </thead>
          <tbody>
            {data.items.map((it) => (
              <tr key={it.clash_id} className="border-t border-border-light" data-testid="clash-risk-row">
                <td className="py-1 pr-3">
                  <span className="capitalize">{it.severity}</span> · {it.trade_a} / {it.trade_b}
                </td>
                <td className="py-1 pr-3 text-content-secondary">{it.explanation}</td>
                <td className="py-1 pr-3 text-right tabular-nums">{fmtCurrency(it.cost_impact, data.currency)}</td>
                <td className="py-1 text-right tabular-nums">{it.risk_score}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
