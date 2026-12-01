// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Site notices register and the notice view: contractor reply with evidence
 * photos per remark, verification remark by remark, escalation, and the
 * issued PDF / Word files.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, CheckCircle2, Clock, FileWarning } from 'lucide-react';
import { Badge, type BadgeVariant } from '@/shared/ui/Badge';
import { Button } from '@/shared/ui/Button';
import { PageHeader } from '@/shared/ui/PageHeader';
import { StatCard } from '@/shared/ui/StatCard';
import { IssueHubLink } from '@/features/issues/IssueHubLink';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useToastStore } from '@/stores/useToastStore';
import {
  NOTICE_STATUSES,
  downloadNotice,
  escalateNotice,
  getNotice,
  listNotices,
  noticeStats,
  respondNotice,
  uploadEvidence,
  verifyRemark,
  type Notice,
  type NoticeStatus,
  type Remark,
} from './api';
import { KIND_LABELS } from './IssueNoticeButton';
import { DraftEditor } from './DraftEditor';

export const STATUS_BADGE: Record<NoticeStatus, BadgeVariant> = {
  draft: 'neutral',
  issued: 'blue',
  responded: 'purple',
  escalated: 'error',
  closed: 'success',
  withdrawn: 'neutral',
};

function StatusBadge({ status }: { status: NoticeStatus }) {
  const { t } = useTranslation();
  return (
    <Badge variant={STATUS_BADGE[status]} size="sm">
      {t(`site_notices.status.${status}`, { defaultValue: status })}
    </Badge>
  );
}

export function SiteNoticesPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { noticeId } = useParams<{ noticeId?: string }>();
  const [search] = useSearchParams();
  const openId = noticeId || search.get('highlight') || '';
  const projectId = useProjectContextStore((s) => s.activeProjectId) || '';
  const [status, setStatus] = useState('');

  const list = useQuery({
    queryKey: ['site-notices', 'list', projectId, status],
    queryFn: () => listNotices({ project_id: projectId || undefined, status: status || undefined }),
  });
  const stats = useQuery({
    queryKey: ['site-notices', 'stats', projectId],
    queryFn: () => noticeStats(projectId || undefined),
  });

  return (
    <div className="space-y-4">
      <PageHeader
        srTitle={t('site_notices.title', { defaultValue: 'Site notices' })}
        subtitle={t('site_notices.subtitle', {
          defaultValue: 'Instructions and notices issued to contractors, and the control of every remark until it is fixed',
        })}
        actions={<IssueHubLink />}
      />

      <div className="grid gap-3 sm:grid-cols-4">
        <StatCard
          label={t('site_notices.stat.open', { defaultValue: 'Open' })}
          value={stats.data?.open ?? 0}
          icon={FileWarning}
        />
        <StatCard
          label={t('site_notices.stat.overdue', { defaultValue: 'Overdue' })}
          value={stats.data?.overdue ?? 0}
          icon={AlertTriangle}
        />
        <StatCard
          label={t('site_notices.stat.closed', { defaultValue: 'Closed' })}
          value={stats.data?.closed ?? 0}
          icon={CheckCircle2}
        />
        <StatCard
          label={t('site_notices.stat.avg_days', { defaultValue: 'Avg. days to close' })}
          value={stats.data?.avg_days_to_close ?? '-'}
          icon={Clock}
        />
      </div>

      <div className="flex items-center gap-2">
        <select
          className="oe-select"
          value={status}
          onChange={(e) => setStatus(e.target.value)}
          aria-label={t('site_notices.filter_status', { defaultValue: 'Status' })}
        >
          <option value="">{t('site_notices.all', { defaultValue: 'All' })}</option>
          <option value="overdue">{t('site_notices.status.overdue', { defaultValue: 'Overdue' })}</option>
          {NOTICE_STATUSES.map((s) => (
            <option key={s} value={s}>
              {t(`site_notices.status.${s}`, { defaultValue: s })}
            </option>
          ))}
        </select>
      </div>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <ul className="divide-y divide-border-light rounded border border-border-light" data-testid="notice-list">
          {(list.data?.items ?? []).length === 0 && (
            <li className="p-4 text-sm text-content-tertiary">
              {t('site_notices.empty', {
                defaultValue: 'No notices yet. Issue one from the NCR, inspection, punch or supervision register.',
              })}
            </li>
          )}
          {(list.data?.items ?? []).map((n) => (
            <li key={n.id}>
              <button
                type="button"
                className={`flex w-full items-start justify-between gap-2 px-3 py-2 text-left text-sm hover:bg-surface-secondary ${
                  n.id === openId ? 'bg-surface-secondary' : ''
                }`}
                onClick={() => navigate(`/site-notices/${n.id}`)}
              >
                <span className="min-w-0">
                  <span className="block font-medium">
                    {n.notice_number ?? t('site_notices.status.draft', { defaultValue: 'Draft' })} {n.subject}
                  </span>
                  <span className="block text-xs text-content-tertiary">
                    {t(KIND_LABELS[n.kind].key, { defaultValue: KIND_LABELS[n.kind].def })} · {n.recipient_name}
                  </span>
                </span>
                <span className="flex shrink-0 items-center gap-1">
                  {n.is_overdue && (
                    <Badge variant="error" size="sm">
                      {t('site_notices.status.overdue', { defaultValue: 'Overdue' })}
                    </Badge>
                  )}
                  <StatusBadge status={n.status} />
                </span>
              </button>
            </li>
          ))}
        </ul>
        {openId ? <NoticeView noticeId={openId} /> : null}
      </div>
    </div>
  );
}

function NoticeView({ noticeId }: { noticeId: string }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const notice = useQuery({ queryKey: ['site-notices', 'one', noticeId], queryFn: () => getNotice(noticeId) });
  const refresh = (n: Notice) => {
    qc.setQueryData(['site-notices', 'one', noticeId], n);
    qc.invalidateQueries({ queryKey: ['site-notices', 'list'] });
    qc.invalidateQueries({ queryKey: ['site-notices', 'stats'] });
  };
  const fail = (e: Error) => addToast({ type: 'error', title: e.message });
  const escalate = useMutation({ mutationFn: () => escalateNotice(noticeId), onSuccess: refresh, onError: fail });

  const n = notice.data;
  if (!n) return <div className="text-sm text-content-tertiary">{t('common.loading', { defaultValue: 'Loading...' })}</div>;
  const live = n.status === 'issued' || n.status === 'responded' || n.status === 'escalated';

  return (
    <section className="space-y-3 rounded border border-border-light p-4" data-testid="notice-view">
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold">
            {n.notice_number ?? t('site_notices.status.draft', { defaultValue: 'Draft' })} · {n.subject}
          </h2>
          <p className="text-xs text-content-tertiary">
            {t(KIND_LABELS[n.kind].key, { defaultValue: KIND_LABELS[n.kind].def })} · {n.preset} · {n.recipient_name}
            {n.response_due_date
              ? ` · ${t('site_notices.due', { defaultValue: 'due {{date}}', date: n.response_due_date })}`
              : ''}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge status={n.status} />
          <Button variant="secondary" size="sm" onClick={() => downloadNotice(n, 'pdf').catch(fail)}>
            PDF
          </Button>
          <Button variant="secondary" size="sm" onClick={() => downloadNotice(n, 'docx').catch(fail)}>
            {t('site_notices.download_docx', { defaultValue: 'Word (.docx)' })}
          </Button>
          {live && n.status !== 'escalated' && (
            <Button variant="danger" size="sm" onClick={() => escalate.mutate()} disabled={escalate.isPending}>
              {t('site_notices.escalate', { defaultValue: 'Escalate' })}
            </Button>
          )}
        </div>
      </header>
      {n.require_photo_evidence && live && (
        <p className="text-xs text-content-secondary">
          {t('site_notices.evidence_required', { defaultValue: 'A photo of the fix is required to close each remark.' })}
        </p>
      )}
      {n.status === 'draft' ? (
        <DraftEditor key={n.updated_at} notice={n} onChange={refresh} onError={fail} />
      ) : (
        <ol className="space-y-3">
          {n.remarks.map((r) => (
            <RemarkRow key={r.id} notice={n} remark={r} live={live} onChange={refresh} onError={fail} />
          ))}
        </ol>
      )}
    </section>
  );
}

function RemarkRow({
  notice,
  remark,
  live,
  onChange,
  onError,
}: {
  notice: Notice;
  remark: Remark;
  live: boolean;
  onChange: (n: Notice) => void;
  onError: (e: Error) => void;
}) {
  const { t } = useTranslation();
  const [reply, setReply] = useState('');
  const [comment, setComment] = useState('');
  const respond = useMutation({
    mutationFn: () => respondNotice(notice.id, { remarks: [{ remark_id: remark.id, response_text: reply }] }),
    onSuccess: (n) => {
      setReply('');
      onChange(n);
    },
    onError,
  });
  const upload = useMutation({
    mutationFn: (file: File) => uploadEvidence(notice.id, remark.id, file),
    onSuccess: onChange,
    onError,
  });
  const verify = useMutation({
    mutationFn: (accepted: boolean) => verifyRemark(notice.id, remark.id, { accepted, comment: comment || null }),
    onSuccess: (n) => {
      setComment('');
      onChange(n);
    },
    onError,
  });
  const open = live && remark.status !== 'verified';

  return (
    <li className="rounded border border-border-light p-3 text-sm" data-testid="remark-row">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="font-medium">
            {remark.ordinal}. {remark.description}
          </div>
          <div className="text-xs text-content-tertiary">
            {[remark.location, remark.norm_ref, remark.required_action].filter(Boolean).join(' · ')}
            {remark.due_date ? ` · ${remark.due_date}` : ''}
          </div>
        </div>
        <span className="flex shrink-0 items-center gap-1">
          {remark.is_overdue && (
            <Badge variant="error" size="sm">
              {t('site_notices.status.overdue', { defaultValue: 'Overdue' })}
            </Badge>
          )}
          <Badge variant={remark.status === 'verified' ? 'success' : remark.status === 'responded' ? 'purple' : 'neutral'} size="sm">
            {t(`site_notices.remark_status.${remark.status}`, { defaultValue: remark.status })}
          </Badge>
        </span>
      </div>
      {remark.response_text && (
        <p className="mt-2 text-content-secondary">
          {t('site_notices.reply', { defaultValue: 'Reply' })}: {remark.response_text}
        </p>
      )}
      {remark.verifier_comment && (
        <p className="mt-1 text-content-secondary">
          {t('site_notices.verifier_comment', { defaultValue: 'Verifier' })}: {remark.verifier_comment}
        </p>
      )}
      {remark.evidence.length > 0 && (
        <p className="mt-1 text-xs text-content-tertiary">
          {t('site_notices.photos', { defaultValue: '{{count}} photo(s)', count: remark.evidence.length })}
        </p>
      )}
      {open && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <input
            className="oe-input min-w-[12rem] flex-1"
            value={reply}
            placeholder={t('site_notices.reply_placeholder', { defaultValue: 'What was done' })}
            onChange={(e) => setReply(e.target.value)}
          />
          <Button size="sm" variant="secondary" disabled={!reply.trim() || respond.isPending} onClick={() => respond.mutate()}>
            {t('site_notices.send_reply', { defaultValue: 'Reply' })}
          </Button>
          <label className="cursor-pointer text-xs text-oe-blue">
            {t('site_notices.add_photo', { defaultValue: 'Add photo' })}
            <input
              type="file"
              accept="image/*"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) upload.mutate(f);
                e.target.value = '';
              }}
            />
          </label>
        </div>
      )}
      {open && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <input
            className="oe-input min-w-[12rem] flex-1"
            value={comment}
            placeholder={t('site_notices.comment_placeholder', { defaultValue: 'Verifier comment' })}
            onChange={(e) => setComment(e.target.value)}
          />
          <Button
            size="sm"
            variant="primary"
            disabled={verify.isPending || (notice.require_photo_evidence && remark.evidence.length === 0)}
            onClick={() => verify.mutate(true)}
          >
            {t('site_notices.accept', { defaultValue: 'Accept fix' })}
          </Button>
          <Button size="sm" variant="ghost" disabled={!comment.trim() || verify.isPending} onClick={() => verify.mutate(false)}>
            {t('site_notices.reject', { defaultValue: 'Send back' })}
          </Button>
        </div>
      )}
    </li>
  );
}
