import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { RefreshCw } from 'lucide-react';
import { Button, Card } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { costModelApi } from './api';

interface Props {
  projectId: string;
  boqs: Array<{ id: string; name: string }>;
  selectedBoqId: string;
  onSelectBoq: (id: string) => void;
  disabledReason?: string;
}

/**
 * "Sync new positions from bid schedule": adds budget lines for bill positions that
 * have none yet. Lines that already exist are never changed or removed.
 */
export function BudgetSyncCard({ projectId, boqs, selectedBoqId, onSelectBoq, disabledReason }: Props) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const boqId = selectedBoqId || boqs[0]?.id || '';

  const { data: status } = useQuery({
    queryKey: ['costmodel', 'budget-sync-status', projectId, boqId],
    queryFn: () => costModelApi.getBudgetSyncStatus(projectId, boqId),
    enabled: !!boqId,
    retry: false,
  });

  const sync = useMutation({
    mutationFn: () => costModelApi.generateBudgetFromBoq(projectId, boqId),
    onSuccess: (lines) => {
      const added = Array.isArray(lines) ? lines.length : 0;
      addToast({
        type: added > 0 ? 'success' : 'info',
        title:
          added > 0
            ? t('costmodel.sync_result_added', {
                defaultValue: 'Budget lines added: {{count}}. Existing lines were not changed.',
                count: added,
              })
            : t('costmodel.sync_result_none', {
                defaultValue: 'Nothing to add: every position already has a budget line.',
              }),
      });
      queryClient.invalidateQueries({ queryKey: ['costmodel'] });
    },
    onError: (err: Error) => {
      addToast({
        type: 'error',
        title: t('costmodel.budget_failed', { defaultValue: 'Failed to generate budget' }),
        message: err.message,
      });
    },
  });

  if (!boqId) return null;
  const unwired = status?.unwired ?? 0;
  const carried = status?.carried ?? 0;
  const carriedChanged = status?.carried_changed ?? 0;
  const unmatched = status?.unmatched ?? 0;
  const revision = status?.budgeted_revision ?? '';
  const blockedReason =
    unmatched > 0
      ? t('costmodel.sync_blocked_revision', {
          defaultValue:
            '"{{name}}" already has a budget and belongs to the same estimate. Positions here without a clear match: {{n}}. Nothing is added, so that no work is counted twice.',
          name: revision,
          n: unmatched,
        })
      : undefined;

  return (
    <Card padding="md">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h3 className="oe-card-title">
            {t('costmodel.sync_title', { defaultValue: 'Sync new positions from bid schedule' })}
          </h3>
          <p className="mt-1 text-xs text-content-tertiary">
            {unwired > 0 && !blockedReason
              ? t('costmodel.sync_hint_unwired', {
                  defaultValue: 'Positions without a budget line: {{count}}.',
                  count: unwired,
                })
              : t('costmodel.sync_hint_uptodate', {
                  defaultValue:
                    'Adds budget lines for positions that have none. Existing lines are never changed or removed.',
                })}
          </p>
          {carried > 0 && (
            <p className="mt-1 text-xs text-content-tertiary">
              {t('costmodel.sync_hint_carried', {
                defaultValue: 'Already budgeted in "{{name}}" and not added again: {{n}}.',
                name: revision,
                n: carried,
              })}
              {carriedChanged > 0 && (
                <>
                  {' '}
                  {t('costmodel.sync_hint_carried_changed', {
                    defaultValue: 'With a different total here: {{n}}. Their budget lines stay unchanged.',
                    n: carriedChanged,
                  })}
                </>
              )}
            </p>
          )}
          {blockedReason && <p className="mt-1 text-xs text-warning-strong">{blockedReason}</p>}
        </div>
        <div className="flex items-center gap-2">
          {boqs.length > 1 && (
            <select
              value={boqId}
              onChange={(e) => onSelectBoq(e.target.value)}
              aria-label={t('costmodel.sync_pick_boq', { defaultValue: 'Bid schedule' })}
              className="oe-select"
            >
              {boqs.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </select>
          )}
          <Button
            variant={unwired > 0 && !blockedReason ? 'primary' : 'secondary'}
            size="md"
            icon={<RefreshCw size={16} />}
            loading={sync.isPending}
            disabledReason={disabledReason ?? blockedReason}
            onClick={() => sync.mutate()}
          >
            {t('costmodel.sync_cta', { defaultValue: 'Sync new positions' })}
          </Button>
        </div>
      </div>
    </Card>
  );
}
