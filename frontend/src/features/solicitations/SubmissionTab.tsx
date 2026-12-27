// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * What the invitation asks to be handed in, who prepared and checked it, and the history of the
 * decisions on this pursuit.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/shared/ui/Button';
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog';
import { DateDisplay } from '@/shared/ui/DateDisplay';
import { EmptyState } from '@/shared/ui/EmptyState';
import { ErrorState } from '@/shared/ui/ErrorState';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { useRoleGate } from '@/shared/lib/useRoleGate';
import { Field } from './Field';
import { EVENT, EVENT_VALUES, ITEM_KIND, ITEM_STATUS, STATUS, label, orNull } from './labels';
import { solicitationsApi, type HistoryEvent, type Requirement, type Solicitation } from './api';

const NEW = { title: '', kind: 'form', mandatory: true, due: '', responsible: '', file_ref: '' };

/** Set by the bid decision or the award, and changed there. */
const DECIDED = ['no_bid', 'awarded', 'lost'];

const localZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';

/** An instant as the value of a `datetime-local` input, in the zone of this browser. */
function toLocalInput(iso: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

export function SubmissionTab({ row }: { row: Solicitation }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const edit = useRoleGate('editor'); // solicitations.create and .update
  const manage = useRoleGate('manager'); // solicitations.delete
  const { confirm, ...confirmProps } = useConfirm();
  const list = useQuery({ queryKey: ['solicitations', 'checklist', row.id], queryFn: () => solicitationsApi.checklist(row.id) });
  const done = () => qc.invalidateQueries({ queryKey: ['solicitations'] });
  const [form, setForm] = useState(NEW);
  const [editing, setEditing] = useState<Requirement | null>(null);
  /** The item being marked as not applicable: that needs a reason first. */
  const [excluding, setExcluding] = useState<{ id: string; reason: string } | null>(null);
  const close = () => {
    setForm(NEW);
    setEditing(null);
  };
  const save = useMutation({
    mutationFn: () => {
      const { due, ...rest } = form;
      const body = { ...rest, title: rest.title.trim() };
      const deadline = { due_at: due ? new Date(due).toISOString() : null, due_timezone: localZone() };
      if (!editing) return solicitationsApi.addRequirement(row.id, { ...body, ...deadline });
      // An untouched deadline keeps the zone it was given in.
      return solicitationsApi.updateRequirement(editing.id, due === toLocalInput(editing.due_at) ? body : { ...body, ...deadline });
    },
    onSuccess: () => {
      close();
      void done();
    },
  });
  const move = useMutation({
    mutationFn: (v: { id: string; status: string; reason?: string }) =>
      solicitationsApi.updateRequirement(v.id, { status: v.status, ...(v.reason ? { reason: v.reason } : {}) }),
    onSuccess: () => {
      setExcluding(null);
      void done();
    },
  });
  const remove = useMutation({ mutationFn: solicitationsApi.deleteRequirement, onSuccess: done });
  const items = list.data?.items ?? [];
  const sum = list.data?.summary;

  const startEdit = (item: Requirement) => {
    setEditing(item);
    setForm({
      title: item.title,
      kind: item.kind,
      mandatory: item.mandatory,
      due: toLocalInput(item.due_at),
      responsible: item.responsible,
      file_ref: item.file_ref,
    });
  };
  async function askRemove(item: Requirement) {
    const ok = await confirm({
      title: t('inspections.section_checklist', { defaultValue: 'Checklist' }),
      message: item.title,
      confirmLabel: t('common.delete', { defaultValue: 'Delete' }),
    });
    if (ok) remove.mutate(item.id);
  }

  return (
    <div className="space-y-3" data-testid="submission-tab">
      <Dates key={`${row.bid_due_date ?? ''}|${row.bid_validity_until ?? ''}`} row={row} onChange={done} />
      {sum && sum.mandatory_total > 0 && (
        <p className="text-sm font-medium" data-testid="checklist-progress">
          {t('solicitations.checklist_progress', {
            checked: sum.mandatory_checked,
            total: sum.mandatory_total,
            left: sum.mandatory_left,
            defaultValue: '{{checked}} of {{total}} mandatory items checked, {{left}} left',
          })}
          {sum.mandatory_overdue > 0 && (
            <span className="text-semantic-error">
              {' '}
              ({t('punch.overdue', { defaultValue: 'Overdue' })}: {sum.mandatory_overdue})
            </span>
          )}
        </p>
      )}
      {list.isError && (
        <ErrorState
          compact
          title={t('common.unable_to_load', { defaultValue: 'Unable to load this section. Please try again.' })}
          onRetry={() => void list.refetch()}
        />
      )}
      {list.data && items.length === 0 && (
        <EmptyState
          title={t('solicitations.checklist_empty', { defaultValue: 'No checklist items yet' })}
          description={t('solicitations.checklist_hint', {
            defaultValue: 'List every form, certificate and signature the invitation asks for, so that nothing is missing when the bid goes out.',
          })}
        />
      )}
      {items.length > 0 && (
        <div className="overflow-x-auto">
          <table className="oe-table" data-testid="checklist">
            <thead>
              <tr>
                <th>{t('solicitations.name', { defaultValue: 'Title' })}</th>
                <th>{t('common.type', { defaultValue: 'Type' })}</th>
                <th>{t('rfi.col_due', { defaultValue: 'Due' })}</th>
                <th>{t('site_prep.responsible_label', { defaultValue: 'Responsible' })}</th>
                <th>{t('solicitations.file_or_link', { defaultValue: 'File or link' })}</th>
                <th>{t('common.status', { defaultValue: 'Status' })}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id}>
                  <td>
                    {item.title}
                    {!item.mandatory && (
                      <span className="text-content-tertiary"> ({t('closeout.insights.optional', { defaultValue: 'Optional' })})</span>
                    )}
                  </td>
                  <td>{label(t, ITEM_KIND, item.kind)}</td>
                  <td>
                    {item.due_at && <DateDisplay value={item.due_at} format="datetime" />}
                    {item.overdue && (
                      <strong className="text-semantic-error"> {t('punch.overdue', { defaultValue: 'Overdue' })}</strong>
                    )}
                  </td>
                  <td>{item.responsible}</td>
                  <td className="break-all">{item.file_ref}</td>
                  <td>
                    <select
                      className="oe-select"
                      aria-label={`${t('common.status', { defaultValue: 'Status' })}: ${item.title}`}
                      value={excluding?.id === item.id ? 'not_applicable' : item.status}
                      disabled={!!edit.reason || move.isPending}
                      title={edit.reason}
                      onChange={(e) => {
                        if (e.target.value === 'not_applicable') setExcluding({ id: item.id, reason: '' });
                        else {
                          setExcluding(null);
                          if (e.target.value !== item.status) move.mutate({ id: item.id, status: e.target.value });
                        }
                      }}
                    >
                      {Object.keys(ITEM_STATUS).map((k) => (
                        <option key={k} value={k}>
                          {label(t, ITEM_STATUS, k)}
                        </option>
                      ))}
                    </select>
                    {excluding?.id === item.id && (
                      <span className="mt-1 flex items-end gap-2">
                        <Field
                          text={t('solicitations.reason', { defaultValue: 'Reason' })}
                          value={excluding.reason}
                          onChange={(reason) => setExcluding({ id: item.id, reason })}
                        />
                        <Button
                          disabled={!excluding.reason.trim()}
                          loading={move.isPending}
                          onClick={() => move.mutate({ ...excluding, status: 'not_applicable' })}
                        >
                          {t('solicitations.save', { defaultValue: 'Save' })}
                        </Button>
                        <Button variant="secondary" onClick={() => setExcluding(null)}>
                          {t('common.cancel', { defaultValue: 'Cancel' })}
                        </Button>
                      </span>
                    )}
                    <span className="block text-xs text-content-tertiary">
                      {item.status === 'not_applicable' && item.reason}
                      {item.status === 'ready' && item.prepared_by_name}
                      {item.status === 'checked' && item.checked_by_name}
                    </span>
                    {item.self_checked && (
                      <span className="block text-xs text-semantic-warning">
                        {t('solicitations.rule_item_self_checked', { defaultValue: 'Prepared and checked by the same person' })}
                      </span>
                    )}
                  </td>
                  <td className="whitespace-nowrap">
                    <Button variant="ghost" size="sm" disabledReason={edit.reason} onClick={() => startEdit(item)}>
                      {t('common.edit', { defaultValue: 'Edit' })}
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      disabledReason={manage.reason}
                      disabled={remove.isPending}
                      onClick={() => void askRemove(item)}
                    >
                      {t('common.delete', { defaultValue: 'Delete' })}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <form
        className="flex flex-wrap items-end gap-2"
        data-testid="checklist-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (form.title.trim() && !edit.reason && !save.isPending) save.mutate();
        }}
      >
        <Field text={t('solicitations.name', { defaultValue: 'Title' })} value={form.title} onChange={(title) => setForm({ ...form, title })} />
        <label className="text-sm">
          {t('common.type', { defaultValue: 'Type' })}
          <select className="oe-select block" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
            {Object.keys(ITEM_KIND).map((k) => (
              <option key={k} value={k}>
                {label(t, ITEM_KIND, k)}
              </option>
            ))}
          </select>
        </label>
        <Field
          type="datetime-local"
          text={`${t('rfi.col_due', { defaultValue: 'Due' })} (${localZone()})`}
          value={form.due}
          onChange={(due) => setForm({ ...form, due })}
        />
        <Field
          text={t('site_prep.responsible_label', { defaultValue: 'Responsible' })}
          value={form.responsible}
          onChange={(responsible) => setForm({ ...form, responsible })}
        />
        <Field
          text={t('solicitations.file_or_link', { defaultValue: 'File or link' })}
          value={form.file_ref}
          onChange={(file_ref) => setForm({ ...form, file_ref })}
        />
        <label className="flex items-center gap-1 text-sm">
          <input type="checkbox" checked={form.mandatory} onChange={(e) => setForm({ ...form, mandatory: e.target.checked })} />
          {t('solicitations.mandatory', { defaultValue: 'Mandatory' })}
        </label>
        <Button type="submit" disabledReason={edit.reason} disabled={!form.title.trim()} loading={save.isPending}>
          {editing ? t('solicitations.save', { defaultValue: 'Save' }) : t('solicitations.add_item', { defaultValue: 'Add item' })}
        </Button>
        {editing && (
          <Button variant="secondary" onClick={close}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
        )}
      </form>
      <History row={row} />
      <ConfirmDialog {...confirmProps} />
    </div>
  );
}

/** When the bid is due, how long it stays valid, and whether it has been sent. */
function Dates({ row, onChange }: { row: Solicitation; onChange: () => void }) {
  const { t } = useTranslation();
  const edit = useRoleGate('editor'); // solicitations.update
  const [due, setDue] = useState(row.bid_due_date ?? '');
  const [validity, setValidity] = useState(row.bid_validity_until ?? '');
  const save = useMutation({
    mutationFn: () => solicitationsApi.update(row.id, { bid_due_date: orNull(due), bid_validity_until: orNull(validity) }),
    onSuccess: onChange,
  });
  const status = useMutation({
    mutationFn: (value: string) => solicitationsApi.update(row.id, { status: value }),
    onSuccess: onChange,
  });
  // The other statuses follow from a decision or an award; they are not picked by hand.
  const choices = [...new Set([row.status, 'estimating', 'submitted', 'cancelled'])];
  return (
    <form
      className="flex flex-wrap items-end gap-2"
      data-testid="submission-dates"
      onSubmit={(e) => {
        e.preventDefault();
        if (!edit.reason && !save.isPending) save.mutate();
      }}
    >
      <Field type="date" text={t('solicitations.bid_due_date', { defaultValue: 'Bid due date' })} value={due} onChange={setDue} />
      <Field type="date" text={t('solicitations.bid_valid_until', { defaultValue: 'Bid valid until' })} value={validity} onChange={setValidity} />
      <Button
        type="submit"
        variant="secondary"
        disabledReason={edit.reason}
        disabled={due === (row.bid_due_date ?? '') && validity === (row.bid_validity_until ?? '')}
        loading={save.isPending}
      >
        {t('solicitations.save', { defaultValue: 'Save' })}
      </Button>
      <label className="text-sm">
        {t('common.status', { defaultValue: 'Status' })}
        <select
          className="oe-select block"
          value={row.status}
          disabled={!!edit.reason || status.isPending || DECIDED.includes(row.status)}
          title={edit.reason}
          onChange={(e) => status.mutate(e.target.value)}
        >
          {choices.map((k) => (
            <option key={k} value={k}>
              {label(t, STATUS, k)}
            </option>
          ))}
        </select>
      </label>
    </form>
  );
}

function History({ row }: { row: Solicitation }) {
  const { t } = useTranslation();
  const events = useQuery({ queryKey: ['solicitations', 'history', row.id], queryFn: () => solicitationsApi.history(row.id) });
  const items = events.data?.items ?? [];
  if (items.length === 0) return null;
  const value = (e: HistoryEvent, v: string) => {
    if (v === '') return '-';
    if (e.kind === 'requirement_due_at') return <DateDisplay value={v} format="datetime" />;
    return label(t, EVENT_VALUES[e.kind] ?? {}, v);
  };
  return (
    <section className="space-y-2">
      <h3 className="oe-card-title">{t('solicitations.history', { defaultValue: 'Decision history' })}</h3>
      <ol className="space-y-1 text-sm" data-testid="solicitation-history">
        {items.map((e, i) => (
          <li key={i} className="flex flex-wrap gap-x-2">
            <span className="text-content-tertiary">
              {e.before_history ? (
                <>
                  {e.decided_on && <DateDisplay value={e.decided_on} />}{' '}
                  {t('solicitations.before_history', { defaultValue: 'Recorded before history was kept' })}
                </>
              ) : (
                <DateDisplay value={e.recorded_at} format="datetime" />
              )}
            </span>
            <span>{e.user_name}</span>
            <span className="font-medium">
              {label(t, EVENT, e.kind)}
              {e.subject &&
                `: ${e.kind === 'estimate_approved' ? `${t('solicitations.revision', { defaultValue: 'Revision' })} ${e.subject}` : e.subject}`}
            </span>
            {(e.from_value || e.to_value) && (
              <span>
                {e.from_value && <>{value(e, e.from_value)} &rarr; </>}
                {value(e, e.to_value)}
              </span>
            )}
            {e.reason && <span className="text-content-secondary">{e.reason}</span>}
          </li>
        ))}
      </ol>
    </section>
  );
}
