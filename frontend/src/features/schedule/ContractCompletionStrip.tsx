// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// The contractual completion dates of the project beside the finish of this
// schedule. Absent while no contract states one, or for a reader without contracts.

import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';

import { Card, DateDisplay } from '@/shared/ui';
import { completionApi, signedDays } from '@/features/contracts/completionApi';

export function ContractCompletionStrip({ projectId, scheduleId }: { projectId: string; scheduleId: string }) {
  const { t } = useTranslation();
  const q = useQuery({
    queryKey: ['contracts', 'completion', 'project', projectId],
    queryFn: () => completionApi.forProject(projectId),
    enabled: !!projectId,
    retry: false,
  });
  if (!q.data?.length) return null;
  return (
    <Card padding="md" className="mb-4" data-testid="contract-completion-strip">
      <h3 className="oe-card-title">{t('contracts.completion.title', { defaultValue: 'Contractual completion' })}</h3>
      <ul className="mt-2 divide-y divide-border-light">
        {q.data.map((line) => {
          const forecast = line.forecasts.find((f) => f.schedule_id === scheduleId);
          return (
            <li key={line.contract_id} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-2 text-xs text-content-secondary">
              <Link
                to={`/contracts?highlight=${encodeURIComponent(line.contract_id)}`}
                className="min-w-[12rem] flex-1 text-sm font-medium text-oe-blue hover:underline"
              >
                {line.code} {line.title}
              </Link>
              <span>
                {t('contracts.completion.original', { defaultValue: 'Agreed date' })}:{' '}
                <DateDisplay value={line.completion_date} />
              </span>
              <span>
                {t('contracts.completion.revised', { defaultValue: 'Revised date' })}:{' '}
                {line.revised_date ? (
                  <DateDisplay value={line.revised_date} />
                ) : (
                  t('projects.works.unknown', { defaultValue: 'Not recorded' })
                )}
              </span>
              {forecast && (
                <span>
                  {t('schedule.forecast_finish', { defaultValue: 'Forecast finish' })}:{' '}
                  <DateDisplay value={forecast.finish} />
                </span>
              )}
              {forecast && forecast.difference_days !== null && (
                <span>
                  {t('contracts.completion.difference', { defaultValue: 'Forecast against revised date (calendar days)' })}:{' '}
                  <bdi className="font-semibold tabular-nums text-content-primary">
                    {signedDays(forecast.difference_days)}
                  </bdi>
                </span>
              )}
            </li>
          );
        })}
      </ul>
    </Card>
  );
}
