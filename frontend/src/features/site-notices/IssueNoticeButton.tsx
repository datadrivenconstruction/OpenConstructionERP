// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * "Issue notice" from a remark register (NCR, inspections, punch list, site
 * supervision): pick the open remarks, choose kind and country preset, draft
 * the notice, preview it as PDF or Word, and issue it. Self-contained so each
 * register adds one line to its header.
 */

import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { fmtList } from '@/shared/lib/formatters';
import { useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { FileWarning } from 'lucide-react';
import { Button } from '@/shared/ui/Button';
import { WideModal } from '@/shared/ui/WideModal';
import { useToastStore } from '@/stores/useToastStore';
import {
  NOTICE_KINDS,
  PRESET_CODES,
  createNotice,
  downloadNotice,
  issueNotice,
  listCandidates,
  problemKey,
  type Notice,
  type NoticeKind,
  type RemarkSource,
} from './api';

export const KIND_LABELS: Record<NoticeKind, { key: string; def: string }> = {
  site_instruction: { key: 'site_notices.kind.site_instruction', def: 'Site instruction' },
  nonconformance_notice: { key: 'site_notices.kind.nonconformance_notice', def: 'Notice of non-conformance' },
  stop_work_order: { key: 'site_notices.kind.stop_work_order', def: 'Stop-work order' },
  defect_notice: { key: 'site_notices.kind.defect_notice', def: 'Defect notice' },
};

const DEFAULT_KIND: Record<RemarkSource, NoticeKind> = {
  ncr: 'nonconformance_notice',
  inspection: 'nonconformance_notice',
  punch_item: 'defect_notice',
  supervision_entry: 'site_instruction',
  manual: 'site_instruction',
};

interface Props {
  projectId: string;
  sourceType: Exclude<RemarkSource, 'manual'>;
  /** Pre-ticked source ids (e.g. the rows selected in the register). */
  selectedIds?: string[];
}

export function IssueNoticeButton({ projectId, sourceType, selectedIds }: Props) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        variant="secondary"
        size="sm"
        icon={<FileWarning size={14} />}
        onClick={() => setOpen(true)}
        disabled={!projectId}
        data-testid="issue-notice-button"
        aria-haspopup="dialog"
      >
        {t('site_notices.issue_notice', { defaultValue: 'Issue notice' })}
      </Button>
      {open && (
        <IssueNoticeDialog
          projectId={projectId}
          sourceType={sourceType}
          selectedIds={selectedIds}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}

function IssueNoticeDialog({ projectId, sourceType, selectedIds, onClose }: Props & { onClose: () => void }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [picked, setPicked] = useState<Set<string>>(() => new Set(selectedIds ?? []));
  const [kind, setKind] = useState<NoticeKind>(DEFAULT_KIND[sourceType]);
  const [preset, setPreset] = useState<string>('');
  const [subject, setSubject] = useState('');
  const [recipient, setRecipient] = useState('');
  const [draft, setDraft] = useState<Notice | null>(null);

  const candidates = useQuery({
    queryKey: ['site-notices', 'candidates', projectId, sourceType],
    queryFn: () => listCandidates(projectId, sourceType),
    enabled: !!projectId,
  });
  const rows = useMemo(() => candidates.data ?? [], [candidates.data]);

  const toggle = (id: string) =>
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const fail = (e: Error) => addToast({ type: 'error', title: e.message });

  const draftMut = useMutation({
    mutationFn: () =>
      createNotice({
        project_id: projectId,
        kind,
        preset: preset || null,
        subject: subject.trim() || (rows.find((r) => picked.has(r.source_id))?.source_label ?? ''),
        recipient_name: recipient.trim(),
        remarks: rows
          .filter((r) => picked.has(r.source_id))
          .map((r) => ({ source_type: r.source_type, source_id: r.source_id })),
      }),
    onSuccess: (n) => {
      setDraft(n);
      qc.invalidateQueries({ queryKey: ['site-notices'] });
    },
    onError: fail,
  });

  const issueMut = useMutation({
    mutationFn: (id: string) => issueNotice(id),
    onSuccess: (n) => {
      qc.invalidateQueries({ queryKey: ['site-notices'] });
      addToast({
        type: 'success',
        title: t('site_notices.issued_toast', { defaultValue: 'Notice {{number}} issued', number: n.notice_number }),
      });
      onClose();
      navigate(`/site-notices/${n.id}`);
    },
    onError: fail,
  });

  const canDraft = picked.size > 0 && !draftMut.isPending;

  return (
    <WideModal
      open
      onClose={onClose}
      busy={draftMut.isPending || issueMut.isPending}
      title={t('site_notices.issue_notice', { defaultValue: 'Issue notice' })}
      subtitle={t('site_notices.issue_subtitle', {
        defaultValue: 'Pick the remarks, choose the notice and the country template, preview it, then issue.',
      })}
      testId="issue-notice-dialog"
      footer={
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={onClose}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          {draft ? (
            <>
              <Button variant="secondary" size="sm" onClick={() => downloadNotice(draft, 'pdf').catch(fail)}>
                {t('site_notices.preview_pdf', { defaultValue: 'Preview PDF' })}
              </Button>
              <Button variant="secondary" size="sm" onClick={() => downloadNotice(draft, 'docx').catch(fail)}>
                {t('site_notices.download_docx', { defaultValue: 'Word (.docx)' })}
              </Button>
              <Button
                variant="primary"
                size="sm"
                onClick={() => issueMut.mutate(draft.id)}
                disabled={issueMut.isPending}
              >
                {t('site_notices.issue', { defaultValue: 'Issue' })}
              </Button>
            </>
          ) : (
            <Button variant="primary" size="sm" onClick={() => draftMut.mutate()} disabled={!canDraft}>
              {t('site_notices.create_draft', { defaultValue: 'Create draft' })}
            </Button>
          )}
        </div>
      }
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1 text-sm">
          <span>{t('site_notices.field.kind', { defaultValue: 'Notice' })}</span>
          <select
            className="oe-select"
            value={kind}
            disabled={!!draft}
            onChange={(e) => setKind(e.target.value as NoticeKind)}
          >
            {NOTICE_KINDS.map((k) => (
              <option key={k} value={k}>
                {t(KIND_LABELS[k].key, { defaultValue: KIND_LABELS[k].def })}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm">
          <span>{t('site_notices.field.preset', { defaultValue: 'Country template' })}</span>
          <select className="oe-select" value={preset} disabled={!!draft} onChange={(e) => setPreset(e.target.value)}>
            <option value="">{t('site_notices.preset_project', { defaultValue: 'From project country' })}</option>
            {PRESET_CODES.map((c) => (
              <option key={c} value={c}>
                {t(`site_notices.preset.${c}`, { defaultValue: c })}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm">
          <span>{t('site_notices.field.subject', { defaultValue: 'Subject' })}</span>
          <input className="oe-input" value={subject} disabled={!!draft} onChange={(e) => setSubject(e.target.value)} />
        </label>
        <label className="flex flex-col gap-1 text-sm">
          <span>{t('site_notices.field.recipient', { defaultValue: 'Contractor' })}</span>
          <input
            className="oe-input"
            value={recipient}
            disabled={!!draft}
            onChange={(e) => setRecipient(e.target.value)}
          />
        </label>
      </div>

      <h3 className="mt-4 mb-2 text-sm font-semibold">
        {t('site_notices.remarks_pick', { defaultValue: 'Remarks ({{count}} selected)', count: picked.size })}
      </h3>
      {candidates.isLoading ? (
        <p className="text-sm text-content-tertiary">{t('common.loading', { defaultValue: 'Loading...' })}</p>
      ) : rows.length === 0 ? (
        <p className="text-sm text-content-tertiary">
          {t('site_notices.no_candidates', { defaultValue: 'No open remarks in this register.' })}
        </p>
      ) : (
        <ul className="max-h-72 divide-y divide-border-light overflow-auto rounded border border-border-light">
          {rows.map((r) => (
            <li key={r.source_id} className="flex items-start gap-2 px-3 py-2 text-sm">
              <input
                type="checkbox"
                className="mt-1"
                checked={picked.has(r.source_id)}
                disabled={!!draft}
                onChange={() => toggle(r.source_id)}
                aria-label={r.source_label}
              />
              <div className="min-w-0">
                <div className="truncate font-medium">{r.source_label || r.description}</div>
                {r.location && <div className="text-xs text-content-tertiary">{r.location}</div>}
                {r.in_notices.length > 0 && (
                  <div className="text-xs text-content-tertiary">
                    {t('site_notices.already_in', {
                      defaultValue: 'Already in {{list}}',
                      list: fmtList(r.in_notices),
                    })}
                  </div>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {draft && <DraftProblems notice={draft} />}
    </WideModal>
  );
}

function DraftProblems({ notice }: { notice: Notice }) {
  const { t } = useTranslation();
  const missing: { key: string; def: string }[] = [];
  if (!notice.recipient_name.trim()) missing.push(problemKey({ code: 'no_recipient' }));
  if (missing.length === 0) {
    return (
      <p className="mt-3 text-sm text-content-secondary">
        {t('site_notices.draft_ready', {
          defaultValue: 'Draft {{count}} remark(s). Preview it, then issue; an issued notice cannot be changed.',
          count: notice.remarks.length,
        })}
      </p>
    );
  }
  return (
    <ul className="mt-3 list-disc pl-5 text-sm text-semantic-error">
      {missing.map((m) => (
        <li key={m.key}>{t(m.key, { defaultValue: m.def })}</li>
      ))}
    </ul>
  );
}
