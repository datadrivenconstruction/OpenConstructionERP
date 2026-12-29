// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// When the works are due under the contract: the date as agreed, the
// extensions granted with their source, the revised date and the forecast.
// A contract without such a date shows one line that offers to add it.

import { useState, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { Button, Card, DateDisplay, RecoveryCard } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { fmtList } from '@/shared/lib/formatters';
import { useToastStore } from '@/stores/useToastStore';
import { completionApi, signedDays, type CompletionExtension, type ContractCompletion } from './completionApi';

const FIELD = 'mt-1 h-8 w-full rounded-md border border-border-light bg-surface-primary px-2 text-sm text-content-primary';
const LABEL = 'min-w-[12rem] flex-1 text-xs text-content-secondary';

export function ContractCompletionPanel({ contractId }: { contractId: string }) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const q = useQuery({
    queryKey: ['contracts', 'completion', contractId],
    queryFn: () => completionApi.get(contractId),
    retry: false,
  });
  const act = useMutation({
    mutationFn: (request: () => Promise<ContractCompletion>) => request(),
    onSuccess: () => {
      setEditing(false);
      void queryClient.invalidateQueries({ queryKey: ['contracts', 'completion'] });
    },
    onError: (e) => {
      addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: getErrorMessage(e) });
    },
  });

  if (q.isError) {
    return (
      <Card padding="sm">
        <RecoveryCard error={q.error} onRetry={() => q.refetch()} />
      </Card>
    );
  }
  if (!q.data) return null;
  const data = q.data;
  const unknown = t('projects.works.unknown', { defaultValue: 'Not recorded' });

  const extension = (row: CompletionExtension, counted: boolean) => (
    <li key={`${row.kind}:${row.id}`} className="py-2 text-xs text-content-secondary">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="min-w-[10rem] flex-1 text-sm text-content-primary">
          {[row.code, row.title].filter(Boolean).join(' ')}
        </span>
        {row.decided_at && <DateDisplay value={row.decided_at} />}
        <bdi className="font-semibold tabular-nums text-content-primary">
          {row.days === null ? unknown : signedDays(row.days)}
        </bdi>
        {(row.assigned || !counted) && (
          <Button
            variant="secondary"
            size="sm"
            disabled={act.isPending}
            onClick={() => act.mutate(() => completionApi.count(contractId, row, !counted))}
          >
            {counted
              ? t('common.undo', { defaultValue: 'Undo' })
              : t('contracts.completion.count', { defaultValue: 'Count on this contract' })}
          </Button>
        )}
      </div>
      {row.also.length > 0 && (
        <p>
          {t('schedule.changes.also', { defaultValue: 'Same extension, counted once:' })} {fmtList(row.also)}
        </p>
      )}
      {row.may_repeat.length > 0 && (
        <p className="text-semantic-warning">
          {t('contracts.completion.may_repeat', {
            defaultValue: 'Same number of days as {{records}}. If it is one extension, link the records on the schedule page.',
            records: fmtList(row.may_repeat),
          })}
        </p>
      )}
    </li>
  );

  return (
    <Card padding="sm" data-testid="contract-completion">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="oe-overline">{t('contracts.completion.title', { defaultValue: 'Contractual completion' })}</p>
        {!editing && (
          <Button variant="secondary" size="sm" onClick={() => setEditing(true)}>
            {data.completion_date
              ? t('common.edit', { defaultValue: 'Edit' })
              : t('common.add', { defaultValue: 'Add' })}
          </Button>
        )}
      </div>
      {(editing || !data.completion_date) && (
        <p className="mt-1 text-xs text-content-secondary">
          {t('contracts.completion.intro', {
            defaultValue:
              'Optional. The date the works are due under the contract, apart from the contract period and the forecast. It moves no activities.',
          })}
        </p>
      )}
      {editing && (
        <CompletionForm
          data={data}
          busy={act.isPending}
          onSave={(update) => act.mutate(() => completionApi.save(contractId, update))}
          onCancel={() => setEditing(false)}
        />
      )}
      {!editing && data.completion_date && (
        <>
          <dl className="mt-2 grid grid-cols-1 gap-2 text-sm sm:grid-cols-3">
            <Fact label={t('contracts.completion.original', { defaultValue: 'Agreed date' })}>
              <DateDisplay value={data.completion_date} />
              {data.source && (
                <span className="block text-xs font-normal text-content-secondary">
                  {t('costs.source', { defaultValue: 'Source' })}: {data.source}
                </span>
              )}
            </Fact>
            <Fact label={t('contracts.eot_days_granted', { defaultValue: 'Days granted' })}>
              <bdi className="tabular-nums">{data.granted_days === null ? unknown : signedDays(data.granted_days)}</bdi>
              <span className="block text-xs font-normal text-content-secondary">
                {data.day_basis === 'working'
                  ? t('staffing.pva.working_days', { defaultValue: 'Working days' })
                  : t('schedule.profiles.opt_elapsed', { defaultValue: 'Calendar days' })}
              </span>
            </Fact>
            <Fact label={t('contracts.completion.revised', { defaultValue: 'Revised date' })}>
              {data.revised_date ? <DateDisplay value={data.revised_date} /> : unknown}
            </Fact>
          </dl>
          {data.granted_days === null && (
            <p className="mt-2 text-xs text-semantic-warning">
              {t('contracts.completion.unknown_days', {
                defaultValue: 'An extension was granted without a number of days, so the revised date cannot be worked out.',
              })}
            </p>
          )}
          {data.calendar_missing && (
            <p className="mt-2 text-xs text-semantic-warning">
              {t('contracts.completion.calendar_missing', {
                defaultValue: 'The chosen work calendar no longer exists. Choose another one to work out the revised date.',
              })}
            </p>
          )}
          {data.stated_date && data.revised_date && data.stated_date.slice(0, 10) !== data.revised_date && (
            <p className="mt-2 text-xs text-semantic-warning">
              {t('contracts.completion.stated', { defaultValue: 'Date stated in {{source}}', source: data.stated_source })}
              : <DateDisplay value={data.stated_date} />
            </p>
          )}
          {data.extensions.length > 0 && (
            <ul className="mt-2 divide-y divide-border-light">{data.extensions.map((row) => extension(row, true))}</ul>
          )}
          {data.unassigned.length > 0 && (
            <>
              <p className="mt-3 text-xs font-medium text-content-secondary">
                {t('contracts.completion.unassigned', { defaultValue: 'Extensions that name no contract, not counted' })}
              </p>
              <ul className="divide-y divide-border-light">{data.unassigned.map((row) => extension(row, false))}</ul>
            </>
          )}
          {data.forecasts.length > 0 && (
            <ul className="mt-3 divide-y divide-border-light border-t border-border-light">
              {data.forecasts.map((f) => (
                <li key={f.schedule_id} className="flex flex-wrap gap-x-4 gap-y-1 py-2 text-xs text-content-secondary">
                  <span className="min-w-[10rem] flex-1 text-sm text-content-primary">{f.name}</span>
                  <span>
                    {t('schedule.forecast_finish', { defaultValue: 'Forecast finish' })}: <DateDisplay value={f.finish} />
                  </span>
                  {f.difference_days !== null && (
                    <span>
                      {t('contracts.completion.difference', {
                        defaultValue: 'Forecast against revised date (calendar days)',
                      })}
                      : <bdi className="font-semibold tabular-nums text-content-primary">{signedDays(f.difference_days)}</bdi>
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </Card>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-content-secondary">{label}</dt>
      <dd className="font-medium text-content-primary">{children}</dd>
    </div>
  );
}

interface CompletionFormProps {
  data: ContractCompletion;
  busy: boolean;
  onSave: (update: Parameters<typeof completionApi.save>[1]) => void;
  onCancel: () => void;
}

function CompletionForm({ data, busy, onSave, onCancel }: CompletionFormProps) {
  const { t } = useTranslation();
  const [day, setDay] = useState(data.completion_date?.slice(0, 10) ?? '');
  const [source, setSource] = useState(data.source ?? '');
  const [basis, setBasis] = useState(data.day_basis);
  const [calendar, setCalendar] = useState(data.calendar_id ?? '');
  return (
    <form
      className="mt-2 flex flex-wrap items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        onSave({
          completion_date: day || null,
          source: source.trim() || null,
          day_basis: basis,
          calendar_id: basis === 'working' && calendar ? calendar : null,
        });
      }}
    >
      <label className={LABEL}>
        {t('contracts.completion.original', { defaultValue: 'Agreed date' })}
        <input type="date" value={day} onChange={(e) => setDay(e.target.value)} className={FIELD} />
      </label>
      <label className={LABEL}>
        {t('costs.source', { defaultValue: 'Source' })}
        <input value={source} maxLength={500} onChange={(e) => setSource(e.target.value)} className={FIELD} />
      </label>
      <label className={LABEL}>
        {t('contracts.completion.basis', { defaultValue: 'Extensions are counted in' })}
        <select
          value={basis}
          onChange={(e) => setBasis(e.target.value as ContractCompletion['day_basis'])}
          className={FIELD}
        >
          <option value="calendar">{t('schedule.profiles.opt_elapsed', { defaultValue: 'Calendar days' })}</option>
          <option value="working">{t('staffing.pva.working_days', { defaultValue: 'Working days' })}</option>
        </select>
      </label>
      {basis === 'working' && (
        <label className={LABEL}>
          {t('data_paths.entity.work_calendar', { defaultValue: 'Work calendar' })}
          <select value={calendar} onChange={(e) => setCalendar(e.target.value)} className={FIELD}>
            <option value="">
              {t('contracts.completion.calendar_country', {
                defaultValue: 'Working week of the country, public holidays not considered',
              })}
            </option>
            {data.calendars.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </label>
      )}
      <Button type="submit" size="sm" loading={busy} disabled={!day && !data.completion_date}>
        {t('common.save', { defaultValue: 'Save' })}
      </Button>
      <Button type="button" variant="secondary" size="sm" onClick={onCancel}>
        {t('common.cancel', { defaultValue: 'Cancel' })}
      </Button>
    </form>
  );
}
