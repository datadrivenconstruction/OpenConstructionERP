/**
 * One-shot "build estimate automatically": match every group, confirm the
 * confident ones, write them to the BOQ and show what is left for review.
 */
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { Wand2 } from 'lucide-react';
import { Button } from '@/shared/ui/Button';
import { Card } from '@/shared/ui/Card';
import { fmtNumber } from '@/shared/lib/formatters';
import { useToastStore } from '@/stores/useToastStore';
import { matchElementsApi, type AutoEstimateResponse } from './api';

interface Props {
  sessionId: string;
  threshold?: number;
}

function money(v: number | string, currency: string | null): string {
  const n = Number(v) || 0;
  return `${fmtNumber(n)}${currency ? ` ${currency}` : ''}`;
}

export function AutoEstimatePanel({ sessionId, threshold }: Props) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);

  const runM = useMutation({
    mutationFn: () => matchElementsApi.autoEstimate(sessionId, threshold != null ? { threshold } : {}),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['match-groups'] }),
    onError: (e: Error) =>
      addToast({
        type: 'error',
        title: t('match.autoEstimate.failed', { defaultValue: 'Automatic estimate failed' }),
        message: e.message,
      }),
  });

  const progressQ = useQuery({
    queryKey: ['match-auto-estimate-progress', sessionId],
    queryFn: () => matchElementsApi.autoEstimateProgress(sessionId),
    enabled: runM.isPending,
    refetchInterval: runM.isPending ? 1000 : false,
  });

  const p = progressQ.data;
  const stageLabel: Record<string, string> = {
    init: t('match.autoEstimate.stageInit', { defaultValue: 'Preparing' }),
    match: t('match.autoEstimate.stageMatch', { defaultValue: 'Matching groups' }),
    confirm: t('match.autoEstimate.stageConfirm', { defaultValue: 'Confirming confident matches' }),
    apply: t('match.autoEstimate.stageApply', { defaultValue: 'Writing BOQ positions' }),
  };
  const r: AutoEstimateResponse | undefined = runM.data;

  return (
    <Card className="space-y-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <p className="text-sm font-semibold text-content-primary">
            {t('match.autoEstimate.title', { defaultValue: 'Build estimate automatically' })}
          </p>
          <p className="text-xs text-content-secondary">
            {t('match.autoEstimate.help', {
              defaultValue:
                'Matches every group to catalogue work items, confirms the confident ones and writes them with their resources to the BOQ. The rest stays for review.',
            })}
          </p>
        </div>
        <Button
          variant="primary"
          icon={<Wand2 className="h-4 w-4" />}
          loading={runM.isPending}
          onClick={() => runM.mutate()}
        >
          {t('match.autoEstimate.run', { defaultValue: 'Build estimate automatically' })}
        </Button>
      </div>

      {runM.isPending && p && p.status === 'running' && (
        <p className="text-xs text-content-secondary" aria-live="polite">
          {stageLabel[p.stage] ?? p.stage}
          {p.total > 0 ? ` · ${p.done} / ${p.total}` : p.done > 0 ? ` · ${p.done}` : ''}
        </p>
      )}

      {r && r.error && (
        <p className="text-xs text-semantic-error">
          {t('match.autoEstimate.noCatalogue', {
            defaultValue: 'The catalogue for this project has no searchable rows. Load or vectorise a catalogue first.',
          })}
        </p>
      )}

      {r && !r.error && (
        <div className="space-y-2 text-sm">
          <div className="grid gap-2 sm:grid-cols-4">
            <Stat label={t('match.autoEstimate.coverage', { defaultValue: 'Coverage' })} value={`${r.coverage_pct}%`} />
            <Stat
              label={t('match.autoEstimate.positions', { defaultValue: 'Positions written' })}
              value={String(r.positions_created)}
            />
            <Stat
              label={t('match.autoEstimate.review', { defaultValue: 'Groups needing review' })}
              value={`${r.groups_needing_review} / ${r.groups_total}`}
            />
            <Stat label={t('match.autoEstimate.total', { defaultValue: 'Total' })} value={money(r.grand_total, r.currency)} />
          </div>
          {Object.keys(r.resource_totals).length > 0 && (
            <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-content-secondary">
              {Object.entries(r.resource_totals).map(([type, v]) => (
                <li key={type}>
                  {t(`match.autoEstimate.type.${type}`, { defaultValue: type })}: {money(v, r.currency)}
                </li>
              ))}
            </ul>
          )}
          {r.boq_id && (
            <Link className="text-xs text-oe-blue underline" to={`/boq/${r.boq_id}`}>
              {t('match.autoEstimate.openBoq', { defaultValue: 'Open the BOQ' })}
            </Link>
          )}
        </div>
      )}
    </Card>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-md border border-border-light px-3 py-2">
      <p className="text-2xs uppercase text-content-tertiary">{label}</p>
      <p className="font-semibold tabular-nums text-content-primary">{value}</p>
    </div>
  );
}
