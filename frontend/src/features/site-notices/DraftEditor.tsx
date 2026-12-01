// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Editing a draft notice in the register: header fields, each remark (with the
 * norm reference some presets require), adding and removing remarks, the
 * problems that still block issuing, and Issue / Delete.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/shared/ui/Button';
import {
  addRemark,
  deleteNotice,
  deleteRemark,
  issueNotice,
  issueProblems,
  problemKey,
  updateNotice,
  updateRemark,
  type Notice,
  type Remark,
  type RemarkPatch,
} from './api';

const FIELDS: { key: keyof RemarkPatch; label: string; def: string; type?: string }[] = [
  { key: 'description', label: 'site_notices.field.description', def: 'Remark' },
  { key: 'location', label: 'site_notices.field.location', def: 'Location' },
  { key: 'norm_ref', label: 'site_notices.field.norm_ref', def: 'Norm reference' },
  { key: 'required_action', label: 'site_notices.field.required_action', def: 'Required action' },
  { key: 'due_date', label: 'site_notices.field.due_date', def: 'Due date', type: 'date' },
];

export function DraftEditor({
  notice,
  onChange,
  onError,
}: {
  notice: Notice;
  onChange: (n: Notice) => void;
  onError: (e: Error) => void;
}) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [subject, setSubject] = useState(notice.subject);
  const [recipient, setRecipient] = useState(notice.recipient_name ?? '');
  const problems = useQuery({
    queryKey: ['site-notices', 'problems', notice.id, notice.updated_at],
    queryFn: () => issueProblems(notice.id),
  });
  const after = (n: Notice) => {
    onChange(n);
    qc.invalidateQueries({ queryKey: ['site-notices', 'problems', notice.id] });
  };
  const saveHeader = useMutation({
    mutationFn: () => updateNotice(notice.id, { subject: subject.trim(), recipient_name: recipient.trim() }),
    onSuccess: after,
    onError,
  });
  const add = useMutation({
    mutationFn: () =>
      addRemark(notice.id, {
        source_type: 'manual',
        description: t('site_notices.new_remark', { defaultValue: 'New remark' }),
      }),
    onSuccess: after,
    onError,
  });
  const issue = useMutation({ mutationFn: () => issueNotice(notice.id), onSuccess: after, onError });
  const remove = useMutation({
    mutationFn: () => deleteNotice(notice.id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['site-notices'] });
      navigate('/site-notices');
    },
    onError,
  });
  const list = problems.data?.problems ?? [];
  const headerDirty = subject.trim() !== notice.subject || recipient.trim() !== (notice.recipient_name ?? '');

  return (
    <div className="space-y-3" data-testid="draft-editor">
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="text-xs text-content-secondary">
          {t('site_notices.subject', { defaultValue: 'Subject' })}
          <input className="oe-input mt-1 w-full" value={subject} onChange={(e) => setSubject(e.target.value)} />
        </label>
        <label className="text-xs text-content-secondary">
          {t('site_notices.recipient', { defaultValue: 'Recipient' })}
          <input className="oe-input mt-1 w-full" value={recipient} onChange={(e) => setRecipient(e.target.value)} />
        </label>
      </div>
      {headerDirty && (
        <Button size="sm" variant="secondary" disabled={saveHeader.isPending} onClick={() => saveHeader.mutate()}>
          {t('common.save', { defaultValue: 'Save' })}
        </Button>
      )}
      <ol className="space-y-3">
        {notice.remarks.map((r) => (
          <RemarkEditor key={r.id} notice={notice} remark={r} onChange={after} onError={onError} />
        ))}
      </ol>
      <Button size="sm" variant="ghost" disabled={add.isPending} onClick={() => add.mutate()}>
        {t('site_notices.add_remark', { defaultValue: 'Add remark' })}
      </Button>
      {list.length > 0 && (
        <ul className="list-disc ps-5 text-xs text-semantic-error" data-testid="issue-problems">
          {list.map((p, i) => {
            const k = problemKey(p);
            return (
              <li key={i}>
                {p.remark ? `#${p.remark} ` : ''}
                {t(k.key, { defaultValue: k.def })}
                {p.field ? ` (${t(`site_notices.field.${p.field}`, { defaultValue: p.field })})` : ''}
              </li>
            );
          })}
        </ul>
      )}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="primary" disabled={issue.isPending || list.length > 0} onClick={() => issue.mutate()}>
          {t('site_notices.issue', { defaultValue: 'Issue' })}
        </Button>
        <Button
          size="sm"
          variant="danger"
          disabled={remove.isPending}
          onClick={() => {
            if (window.confirm(t('site_notices.delete_confirm', { defaultValue: 'Delete this draft?' }))) remove.mutate();
          }}
        >
          {t('common.delete', { defaultValue: 'Delete' })}
        </Button>
      </div>
    </div>
  );
}

function RemarkEditor({
  notice,
  remark,
  onChange,
  onError,
}: {
  notice: Notice;
  remark: Remark;
  onChange: (n: Notice) => void;
  onError: (e: Error) => void;
}) {
  const { t } = useTranslation();
  const initial = (): RemarkPatch =>
    Object.fromEntries(FIELDS.map((f) => [f.key, (remark[f.key as keyof Remark] as string | null) ?? ''])) as RemarkPatch;
  const [draft, setDraft] = useState<RemarkPatch>(initial);
  const dirty = FIELDS.some((f) => (draft[f.key] ?? '') !== ((remark[f.key as keyof Remark] as string | null) ?? ''));
  const save = useMutation({
    mutationFn: () => {
      const body: RemarkPatch = {};
      for (const f of FIELDS) {
        const v = (draft[f.key] ?? '').trim();
        if (!v && f.key === 'description') continue;
        if (v !== (((remark[f.key as keyof Remark] as string | null) ?? '').trim())) {
          (body as Record<string, string | null>)[f.key] = v || (f.key === 'due_date' ? null : '');
        }
      }
      return updateRemark(notice.id, remark.id, body);
    },
    onSuccess: onChange,
    onError,
  });
  const drop = useMutation({ mutationFn: () => deleteRemark(notice.id, remark.id), onSuccess: onChange, onError });

  return (
    <li className="rounded border border-border-light p-3 text-sm" data-testid="remark-editor">
      <div className="mb-2 font-medium">#{remark.ordinal}</div>
      <div className="grid gap-2 sm:grid-cols-2">
        {FIELDS.map((f) => (
          <label key={f.key} className={`text-xs text-content-secondary ${f.key === 'description' ? 'sm:col-span-2' : ''}`}>
            {t(f.label, { defaultValue: f.def })}
            <input
              className="oe-input mt-1 w-full"
              type={f.type ?? 'text'}
              value={draft[f.key] ?? ''}
              onChange={(e) => setDraft((d) => ({ ...d, [f.key]: e.target.value }))}
              data-field={f.key}
            />
          </label>
        ))}
      </div>
      <div className="mt-2 flex gap-2">
        <Button size="sm" variant="secondary" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>
          {t('common.save', { defaultValue: 'Save' })}
        </Button>
        <Button size="sm" variant="ghost" disabled={drop.isPending} onClick={() => drop.mutate()}>
          {t('site_notices.remove_remark', { defaultValue: 'Remove' })}
        </Button>
      </div>
    </li>
  );
}
