// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Approved changes and granted extensions of time, listed on the working
// schedule until the planner has revised the activities and marks them as handled.

import { useState, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { CalendarClock } from 'lucide-react';

import { Badge, Button, Card, DateDisplay, RecoveryCard } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { useRoleReason } from '@/shared/lib/permissionReason';
import { useToastStore } from '@/stores/useToastStore';
import { approvedChangesApi, type ApprovedChange, type ApprovedChanges, type ChangeRef } from './approvedChangesApi';

const QUERY_KEY = ['schedule', 'approved-changes'];
const ALL = '__all__';

const keyOf = (ref: ChangeRef) => `${ref.kind}:${ref.id}`;
const nameOf = (record: { code: string; title: string }) => [record.code, record.title].filter(Boolean).join(' ');
const signed = (days: number) => (days > 0 ? `+${days}` : String(days));

interface ApprovedChangesCardProps {
  scheduleId: string;
  canEdit: boolean;
}

export function ApprovedChangesCard({ scheduleId, canEdit }: ApprovedChangesCardProps) {
  const { t } = useTranslation();
  const canEditReason = useRoleReason(canEdit, 'editor');
  const addToast = useToastStore((s) => s.addToast);
  const queryClient = useQueryClient();
  // The row (or ALL) whose form is open.
  const [form, setForm] = useState<{ kind: 'mark' | 'link'; target: string } | null>(null);
  const [note, setNote] = useState('');
  const [sameAs, setSameAs] = useState('');

  const q = useQuery({
    queryKey: [...QUERY_KEY, scheduleId],
    queryFn: () => approvedChangesApi.list(scheduleId),
    enabled: !!scheduleId,
  });

  const act = useMutation({
    mutationFn: (request: () => Promise<ApprovedChanges>) => request(),
    onSuccess: () => {
      setForm(null);
      // Other schedules of the project and the completion dates read the same records.
      void queryClient.invalidateQueries({ queryKey: QUERY_KEY });
      void queryClient.invalidateQueries({ queryKey: ['contracts', 'completion'] });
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
  const elsewhere = q.data?.elsewhere ?? [];
  const handled = q.data?.handled ?? [];
  if (awaiting.length === 0 && elsewhere.length === 0 && handled.length === 0) return null;
  const several = (q.data?.working_schedules ?? 0) > 1;
  const others = [...awaiting, ...elsewhere, ...handled];

  const open = (kind: 'mark' | 'link', target: string) => {
    setNote('');
    setSameAs('');
    setForm({ kind, target });
  };
  const isOpen = (kind: 'mark' | 'link', target: string) => form?.kind === kind && form.target === target;

  const button = (label: string, onClick: () => void) => (
    <Button variant="secondary" size="sm" disabledReason={canEditReason} disabled={act.isPending} onClick={onClick}>
      {label}
    </Button>
  );
  const cancel = (
    <Button type="button" variant="secondary" size="sm" onClick={() => setForm(null)}>
      {t('common.cancel', { defaultValue: 'Cancel' })}
    </Button>
  );
  const field = 'mt-1 h-8 w-full rounded-md border border-border-light bg-surface-primary px-2 text-sm text-content-primary';

  const noteForm = (changes: ApprovedChange[]) => (
    <form
      className="mt-2 flex flex-wrap items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        act.mutate(() => approvedChangesApi.markHandled(scheduleId, changes, note.trim()));
      }}
    >
      <label className="min-w-[14rem] flex-1 text-xs text-content-secondary">
        {t('schedule.changes.note', { defaultValue: 'Note (optional)' })}
        <input value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} className={field} />
      </label>
      <Button type="submit" size="sm" loading={act.isPending}>
        {t('schedule.changes.mark', { defaultValue: 'Mark as handled' })}
      </Button>
      {cancel}
    </form>
  );

  const linkForm = (change: ApprovedChange) => {
    const options = others.filter((o) => keyOf(o) !== keyOf(change));
    const chosen = options.find((o) => keyOf(o) === sameAs);
    return (
      <form
        className="mt-2 flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (chosen) act.mutate(() => approvedChangesApi.link(scheduleId, change, chosen));
        }}
      >
        <label className="min-w-[14rem] flex-1 text-xs text-content-secondary">
          {t('schedule.changes.same_as', { defaultValue: 'Same extension as (its days will count)' })}
          <select value={sameAs} onChange={(e) => setSameAs(e.target.value)} className={field}>
            <option value="" />
            {options.map((o) => (
              <option key={keyOf(o)} value={keyOf(o)}>
                {`${kindLabel(o, t)} · ${nameOf(o)}${o.days === null ? '' : ` (${signed(o.days)})`}`}
              </option>
            ))}
          </select>
        </label>
        <Button type="submit" size="sm" loading={act.isPending} disabled={!chosen}>
          {t('common.save', { defaultValue: 'Save' })}
        </Button>
        {cancel}
      </form>
    );
  };

  const row = (change: ApprovedChange, actions: ReactNode, below?: ReactNode) => (
    <li key={keyOf(change)} className="py-2">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <ChangeFacts change={change} />
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </div>
      {change.also.length > 0 && (
        <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-content-secondary">
          {t('schedule.changes.also', { defaultValue: 'Same extension, counted once:' })}
          {change.also.map((record) => (
            <span key={keyOf(record)} className="inline-flex flex-wrap items-center gap-1">
              {kindLabel(record, t)} {nameOf(record)}
              {record.days !== null && <bdi className="tabular-nums">({signed(record.days)})</bdi>}
              {record.linked &&
                !change.handling &&
                button(t('prefab.unlink', { defaultValue: 'Unlink' }), () =>
                  act.mutate(() => approvedChangesApi.link(scheduleId, record, null)),
                )}
            </span>
          ))}
        </p>
      )}
      {below}
    </li>
  );

  const assignLabel = t('schedule.changes.assign', { defaultValue: 'Belongs to this schedule' });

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
                onClick={() => open('mark', ALL)}
              >
                {t('schedule.changes.mark_all', { defaultValue: 'Mark all as handled' })}
              </Button>
            )}
          </div>
          <p className="mt-1 text-xs text-content-secondary">
            {t('schedule.changes.hint', {
              defaultValue:
                'These approved changes add time or change the scope. Revise the affected activities, then mark each change as handled. No dates are moved automatically.',
            })}
          </p>
          {several && (
            <p className="mt-1 text-xs text-content-secondary">
              {t('schedule.changes.several', {
                defaultValue:
                  'A change shows on every working schedule of this project until you say which one it belongs to. Once handled, it is cleared on all of them.',
              })}
            </p>
          )}
          {isOpen('mark', ALL) && noteForm(awaiting)}
          <ul className="mt-3 divide-y divide-border-light">
            {awaiting.map((change) =>
              row(
                change,
                <>
                  {change.schedule_id
                    ? button(t('schedule.changes.release', { defaultValue: 'Show on all schedules' }), () =>
                        act.mutate(() => approvedChangesApi.assign(scheduleId, change, false)),
                      )
                    : several &&
                      button(assignLabel, () => act.mutate(() => approvedChangesApi.assign(scheduleId, change, true)))}
                  {others.length > 1 &&
                    change.days !== 0 &&
                    button(t('prefab.link_action', { defaultValue: 'Link' }), () => open('link', keyOf(change)))}
                  {button(t('schedule.changes.mark', { defaultValue: 'Mark as handled' }), () =>
                    open('mark', keyOf(change)),
                  )}
                </>,
                <>
                  {isOpen('mark', keyOf(change)) && noteForm([change])}
                  {isOpen('link', keyOf(change)) && linkForm(change)}
                </>,
              ),
            )}
          </ul>
        </>
      )}
      {elsewhere.length > 0 && (
        <details className={awaiting.length > 0 ? 'mt-3' : undefined}>
          <summary className="cursor-pointer text-xs text-content-secondary">
            {t('schedule.changes.elsewhere', { defaultValue: 'On other schedules ({{n}})', n: elsewhere.length })}
          </summary>
          <ul className="mt-2 divide-y divide-border-light">
            {elsewhere.map((change) =>
              row(
                change,
                button(assignLabel, () => act.mutate(() => approvedChangesApi.assign(scheduleId, change, true))),
                <p className="text-xs text-content-tertiary">{change.schedule_name}</p>,
              ),
            )}
          </ul>
        </details>
      )}
      {handled.length > 0 && (
        <details className={awaiting.length + elsewhere.length > 0 ? 'mt-3' : undefined}>
          <summary className="cursor-pointer text-xs text-content-secondary">
            {t('schedule.changes.handled_title', { defaultValue: 'Handled changes ({{n}})', n: handled.length })}
          </summary>
          <ul className="mt-2 divide-y divide-border-light">
            {handled.map((change) =>
              row(
                change,
                null,
                change.handling && (
                  <p className="text-xs text-content-tertiary">
                    {change.handling.by_name} · <DateDisplay value={change.handling.at} format="datetime" />
                    {several && change.schedule_name ? ` · ${change.schedule_name}` : ''}
                    {change.handling.note ? ` · ${change.handling.note}` : ''}
                  </p>
                ),
              ),
            )}
          </ul>
        </details>
      )}
    </Card>
  );
}

function kindLabel(record: ChangeRef, t: TFunction): string {
  if (record.kind === 'change_order') return t('commitment.link.change_order', { defaultValue: 'Change order' });
  if (record.kind === 'variation_order') {
    return t('commitment.link.variation_order', { defaultValue: 'Variation order' });
  }
  return t('contracts.eot_title', { defaultValue: 'Extension of time' });
}

function linkTo(change: ApprovedChange): string {
  const id = encodeURIComponent(change.id);
  if (change.kind === 'change_order') return `/changeorders?highlight=${id}`;
  if (change.kind === 'contract_eot') return `/contracts?highlight=${encodeURIComponent(change.contract_id ?? '')}`;
  return `/variations?tab=${change.kind === 'variation_order' ? 'orders' : 'eot'}&highlight=${id}`;
}

function ChangeFacts({ change }: { change: ApprovedChange }) {
  const { t } = useTranslation();
  const scope = [
    [t('changeorders.type_added', { defaultValue: 'Added' }), change.scope.added],
    [t('changeorders.type_removed', { defaultValue: 'Removed' }), change.scope.removed],
    [t('changeorders.type_modified', { defaultValue: 'Modified' }), change.scope.changed],
  ].filter(([, n]) => n);
  return (
    <>
      <span className="min-w-[12rem] flex-1 text-sm">
        <span className="block text-xs text-content-tertiary">{kindLabel(change, t)}</span>
        <Link to={linkTo(change)} className="font-medium text-oe-blue hover:underline">
          {nameOf(change)}
        </Link>
      </span>
      {scope.length > 0 && (
        <span className="text-xs text-content-secondary">
          {scope.map(([label, n]) => `${label}: ${n}`).join(' · ')}
        </span>
      )}
      <span className="text-xs text-content-secondary">
        {t('schedule.changes.days', { defaultValue: 'Time impact (days)' })}:{' '}
        <bdi className="font-semibold tabular-nums text-content-primary">
          {change.days === null ? t('projects.works.unknown', { defaultValue: 'Not recorded' }) : signed(change.days)}
        </bdi>
      </span>
      {change.approved_at && (
        <span className="text-xs text-content-secondary">
          {t('schedule.changes.approved', { defaultValue: 'Approved on' })}: <DateDisplay value={change.approved_at} />
        </span>
      )}
    </>
  );
}
