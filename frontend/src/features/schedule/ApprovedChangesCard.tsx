// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Approved change orders with a time impact, listed on the working schedule
// until the planner has revised the activities and marks them as handled.

import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { CalendarClock } from 'lucide-react';

import { Badge, Button, Card, DateDisplay, RecoveryCard } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { useRoleReason } from '@/shared/lib/permissionReason';
import { useToastStore } from '@/stores/useToastStore';
import { approvedChangesApi, type ApprovedChange } from './approvedChangesApi';

const QUERY_KEY = ['schedule', 'approved-changes'];
const ALL = '__all__';

interface ApprovedChangesCardProps {
  scheduleId: string;
  canEdit: boolean;
}

export function ApprovedChangesCard({ scheduleId, canEdit }: ApprovedChangesCardProps) {
  const { t } = useTranslation();
  const canEditReason = useRoleReason(canEdit, 'editor');
  const addToast = useToastStore((s) => s.addToast);
  const queryClient = useQueryClient();
  // The change order being marked, or ALL; null when no note form is open.
  const [marking, setMarking] = useState<string | null>(null);
  const [note, setNote] = useState('');

  const q = useQuery({
    queryKey: [...QUERY_KEY, scheduleId],
    queryFn: () => approvedChangesApi.list(scheduleId),
    enabled: !!scheduleId,
  });

  const mark = useMutation({
    mutationFn: (ids: string[]) => approvedChangesApi.markHandled(scheduleId, ids, note.trim()),
    onSuccess: () => {
      setMarking(null);
      setNote('');
      // Every schedule of the project shows the same list.
      void queryClient.invalidateQueries({ queryKey: QUERY_KEY });
    },
    onError: (e) => {
      addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: getErrorMessage(e) });
    },
  });

  if (q.isError) {
    return (
      <Card padding="md" className="mb-4">
        <RecoveryCard error={q.error} onRetry={() => q.refetch()} />
      </Card>
    );
  }
  const awaiting = q.data?.awaiting ?? [];
  const handled = q.data?.handled ?? [];
  if (awaiting.length === 0 && handled.length === 0) return null;

  const open = (target: string) => {
    setNote('');
    setMarking(target);
  };

  const noteForm = (ids: string[]) => (
    <form
      className="mt-2 flex flex-wrap items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        mark.mutate(ids);
      }}
    >
      <label className="min-w-[14rem] flex-1 text-xs text-content-secondary">
        {t('schedule.changes.note', { defaultValue: 'Note (optional)' })}
        <input
          value={note}
          maxLength={1000}
          onChange={(e) => setNote(e.target.value)}
          className="mt-1 h-8 w-full rounded-md border border-border-light bg-surface-primary px-2 text-sm text-content-primary"
        />
      </label>
      <Button type="submit" size="sm" loading={mark.isPending}>
        {t('schedule.changes.mark', { defaultValue: 'Mark as handled' })}
      </Button>
      <Button type="button" variant="secondary" size="sm" onClick={() => setMarking(null)}>
        {t('common.cancel', { defaultValue: 'Cancel' })}
      </Button>
    </form>
  );

  return (
    <Card padding="md" className="mb-4" data-testid="approved-changes">
      {awaiting.length > 0 && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <CalendarClock size={16} className="shrink-0 text-semantic-warning" />
            <h3 className="oe-card-title">
              {t('schedule.changes.title', { defaultValue: 'Approved changes awaiting planning' })}
            </h3>
            <Badge variant="warning">{awaiting.length}</Badge>
            {awaiting.length > 1 && (
              <Button
                variant="secondary"
                size="sm"
                className="ms-auto"
                disabledReason={canEditReason}
                onClick={() => open(ALL)}
              >
                {t('schedule.changes.mark_all', { defaultValue: 'Mark all as handled' })}
              </Button>
            )}
          </div>
          <p className="mt-1 text-xs text-content-secondary">
            {t('schedule.changes.hint', {
              defaultValue:
                'These approved change orders have a time impact. Revise the affected activities, then mark each change as handled. No dates are moved automatically.',
            })}
          </p>
          {(q.data?.working_schedules ?? 0) > 1 && (
            <p className="mt-1 text-xs text-content-secondary">
              {t('schedule.changes.several', {
                defaultValue:
                  'Every working schedule of this project shows this list. A change marked as handled here is cleared on all of them.',
              })}
            </p>
          )}
          {marking === ALL && noteForm(awaiting.map((c) => c.change_order_id))}
          <ul className="mt-3 divide-y divide-border-light">
            {awaiting.map((change) => (
              <li key={change.change_order_id} className="py-2">
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                  <ChangeFacts change={change} />
                  <Button
                    variant="secondary"
                    size="sm"
                    disabledReason={canEditReason}
                    onClick={() => open(change.change_order_id)}
                  >
                    {t('schedule.changes.mark', { defaultValue: 'Mark as handled' })}
                  </Button>
                </div>
                {marking === change.change_order_id && noteForm([change.change_order_id])}
              </li>
            ))}
          </ul>
        </>
      )}
      {handled.length > 0 && (
        <details className={awaiting.length > 0 ? 'mt-3' : undefined}>
          <summary className="cursor-pointer text-xs text-content-secondary">
            {t('schedule.changes.handled_title', { defaultValue: 'Handled changes ({{n}})', n: handled.length })}
          </summary>
          <ul className="mt-2 divide-y divide-border-light">
            {handled.map((change) => (
              <li key={change.change_order_id} className="py-2">
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                  <ChangeFacts change={change} />
                </div>
                {change.handling && (
                  <p className="text-xs text-content-tertiary">
                    {change.handling.by_name} · <DateDisplay value={change.handling.at} format="datetime" />
                    {change.handling.note ? ` · ${change.handling.note}` : ''}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
    </Card>
  );
}

function ChangeFacts({ change }: { change: ApprovedChange }) {
  const { t } = useTranslation();
  return (
    <>
      <Link
        to={`/changeorders?highlight=${encodeURIComponent(change.change_order_id)}`}
        className="min-w-[12rem] flex-1 text-sm font-medium text-oe-blue hover:underline"
      >
        {change.code} {change.title}
      </Link>
      <span className="text-xs text-content-secondary">
        {t('schedule.changes.days', { defaultValue: 'Time impact (days)' })}:{' '}
        <bdi className="font-semibold tabular-nums text-content-primary">
          {change.days > 0 ? `+${change.days}` : change.days}
        </bdi>
      </span>
      <span className="text-xs text-content-secondary">
        {t('schedule.changes.approved', { defaultValue: 'Approved on' })}: <DateDisplay value={change.approved_at} />
      </span>
    </>
  );
}
