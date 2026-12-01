// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Register tools on the Issue Hub header: saved views, export to Excel/PDF
// (filed as a project document), and guest links on the current issue set.

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Bookmark, FileDown, Share2, Trash2, Copy } from 'lucide-react';
import { Button, WideModal } from '@/shared/ui';
import { DateDisplay } from '@/shared/ui/DateDisplay';
import { getErrorMessage } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import type { IssueSortKey } from './issueSources';
import {
  createIssueShare,
  createSavedView,
  deleteSavedView,
  exportRegister,
  fetchIssueShareEvents,
  fetchIssueShares,
  fetchSavedViews,
  revokeIssueShare,
  type IssueFilters,
  type IssueShareLink,
  type SharePermission,
} from './api';

const selectCls = 'oe-select oe-input-lg';

export function IssueRegisterTools({
  projectId,
  filters,
  sort,
  onApplyView,
}: {
  projectId: string;
  filters: IssueFilters;
  sort: IssueSortKey;
  onApplyView: (filters: IssueFilters, sort: IssueSortKey) => void;
}) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [viewId, setViewId] = useState('');
  const [saveOpen, setSaveOpen] = useState(false);
  const [shareOpen, setShareOpen] = useState(false);

  const views = useQuery({
    queryKey: ['issues-views', projectId],
    queryFn: () => fetchSavedViews(projectId),
    staleTime: 60_000,
  });

  const fail = (e: unknown) =>
    addToast({ type: 'error', title: t('issues.action_failed', { defaultValue: 'Action failed' }), message: getErrorMessage(e) });

  const exportMut = useMutation({
    mutationFn: (format: 'xlsx' | 'pdf') =>
      exportRegister({ project_id: projectId, format, filters, sort, view_id: viewId || undefined }),
    onSuccess: (r) =>
      addToast({
        type: 'success',
        title: t('issues.export_done', { defaultValue: 'Register exported' }),
        message: t('issues.export_done_desc', {
          defaultValue: '{{name}} ({{rows}} rows) was filed in the project documents.',
          name: r.name,
          rows: r.rows,
        }),
      }),
    onError: fail,
  });

  const removeView = useMutation({
    mutationFn: (id: string) => deleteSavedView(id),
    onSuccess: () => {
      setViewId('');
      void qc.invalidateQueries({ queryKey: ['issues-views', projectId] });
    },
    onError: fail,
  });

  const current = views.data?.find((v) => v.id === viewId);

  return (
    <>
      <select
        value={viewId}
        aria-label={t('issues.saved_views', { defaultValue: 'Saved views' })}
        className={selectCls + ' max-w-[200px]'}
        onChange={(e) => {
          const id = e.target.value;
          setViewId(id);
          const v = views.data?.find((x) => x.id === id);
          if (v) onApplyView(v.filters, v.sort);
        }}
      >
        <option value="">{t('issues.saved_views', { defaultValue: 'Saved views' })}</option>
        {(views.data ?? []).map((v) => (
          <option key={v.id} value={v.id}>
            {v.name}
            {v.is_shared && !v.is_mine ? ` (${t('issues.view_shared', { defaultValue: 'shared' })})` : ''}
          </option>
        ))}
      </select>
      {current?.is_mine && (
        <Button
          variant="ghost"
          size="sm"
          aria-label={t('issues.delete_view', { defaultValue: 'Delete view' })}
          onClick={() => removeView.mutate(current.id)}
          icon={<Trash2 size={14} />}
        />
      )}
      <Button variant="secondary" size="sm" icon={<Bookmark size={14} />} onClick={() => setSaveOpen(true)}>
        {t('issues.save_view', { defaultValue: 'Save view' })}
      </Button>
      <Button
        variant="secondary"
        size="sm"
        icon={<FileDown size={14} />}
        disabled={exportMut.isPending}
        onClick={() => exportMut.mutate('xlsx')}
      >
        {t('issues.export_xlsx', { defaultValue: 'Excel' })}
      </Button>
      <Button
        variant="secondary"
        size="sm"
        icon={<FileDown size={14} />}
        disabled={exportMut.isPending}
        onClick={() => exportMut.mutate('pdf')}
      >
        {t('issues.export_pdf', { defaultValue: 'PDF' })}
      </Button>
      <Button variant="secondary" size="sm" icon={<Share2 size={14} />} onClick={() => setShareOpen(true)}>
        {t('issues.share', { defaultValue: 'Share' })}
      </Button>

      {saveOpen && (
        <SaveViewDialog
          projectId={projectId}
          filters={filters}
          sort={sort}
          onClose={() => setSaveOpen(false)}
          onSaved={(id) => {
            setViewId(id);
            setSaveOpen(false);
            void qc.invalidateQueries({ queryKey: ['issues-views', projectId] });
          }}
          onError={fail}
        />
      )}
      {shareOpen && (
        <ShareDialog
          projectId={projectId}
          filters={filters}
          viewId={viewId || undefined}
          onClose={() => setShareOpen(false)}
          onError={fail}
        />
      )}
    </>
  );
}

function SaveViewDialog({
  projectId,
  filters,
  sort,
  onClose,
  onSaved,
  onError,
}: {
  projectId: string;
  filters: IssueFilters;
  sort: IssueSortKey;
  onClose: () => void;
  onSaved: (id: string) => void;
  onError: (e: unknown) => void;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState('');
  const [shared, setShared] = useState(false);
  const save = useMutation({
    mutationFn: () => createSavedView({ project_id: projectId, name: name.trim(), filters, sort, is_shared: shared }),
    onSuccess: (v) => onSaved(v.id),
    onError,
  });
  return (
    <WideModal
      open
      onClose={onClose}
      busy={save.isPending}
      size="sm"
      title={t('issues.save_view', { defaultValue: 'Save view' })}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button disabled={!name.trim() || save.isPending} onClick={() => save.mutate()}>
            {t('common.save', { defaultValue: 'Save' })}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <input
          autoFocus
          value={name}
          maxLength={120}
          onChange={(e) => setName(e.target.value)}
          placeholder={t('issues.view_name', { defaultValue: 'View name' })}
          aria-label={t('issues.view_name', { defaultValue: 'View name' })}
          className="oe-input oe-input-lg w-full"
        />
        <label className="inline-flex items-center gap-2 text-sm text-content-secondary">
          <input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} />
          {t('issues.view_share_team', { defaultValue: 'Share with the project team' })}
        </label>
      </div>
    </WideModal>
  );
}

function ShareDialog({
  projectId,
  filters,
  viewId,
  onClose,
  onError,
}: {
  projectId: string;
  filters: IssueFilters;
  viewId?: string;
  onClose: () => void;
  onError: (e: unknown) => void;
}) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [permission, setPermission] = useState<SharePermission>('respond');
  const [days, setDays] = useState('');
  const [password, setPassword] = useState('');
  const [label, setLabel] = useState('');
  const [eventsFor, setEventsFor] = useState<string | null>(null);

  const links = useQuery({ queryKey: ['issues-shares', projectId], queryFn: () => fetchIssueShares(projectId) });
  const events = useQuery({
    queryKey: ['issues-share-events', eventsFor],
    queryFn: () => fetchIssueShareEvents(eventsFor!),
    enabled: !!eventsFor,
  });
  const refresh = () => void qc.invalidateQueries({ queryKey: ['issues-shares', projectId] });

  const create = useMutation({
    mutationFn: () =>
      createIssueShare({
        project_id: projectId,
        view_id: viewId,
        filters: viewId ? undefined : filters,
        permission,
        expires_in_days: days ? Number(days) : undefined,
        password: password || undefined,
        label: label.trim() || undefined,
      }),
    onSuccess: (l) => {
      refresh();
      void copyUrl(l);
    },
    onError,
  });
  const revoke = useMutation({ mutationFn: (id: string) => revokeIssueShare(id), onSuccess: refresh, onError });

  const copyUrl = async (l: IssueShareLink) => {
    try {
      await navigator.clipboard.writeText(new URL(l.public_url, window.location.origin).toString());
    } catch {
      // Clipboard blocked: the URL stays visible in the list.
    }
  };

  return (
    <WideModal
      open
      onClose={onClose}
      size="lg"
      title={t('issues.share_title', { defaultValue: 'Share issues with a guest' })}
      subtitle={t('issues.share_subtitle', {
        defaultValue:
          'The guest sees the issues that match this view when they open the link. Replies are recorded under their name and the assignee is notified.',
      })}
    >
      <div className="space-y-5">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <select
            value={permission}
            onChange={(e) => setPermission(e.target.value as SharePermission)}
            aria-label={t('issues.share_permission', { defaultValue: 'Guest can' })}
            className={selectCls}
          >
            <option value="view">{t('issues.perm_view', { defaultValue: 'View only' })}</option>
            <option value="comment">{t('issues.perm_comment', { defaultValue: 'View and comment' })}</option>
            <option value="respond">{t('issues.perm_respond', { defaultValue: 'View and respond' })}</option>
          </select>
          <input
            type="number"
            min={1}
            max={365}
            value={days}
            onChange={(e) => setDays(e.target.value)}
            placeholder={t('issues.share_days', { defaultValue: 'Expires in days (project default)' })}
            aria-label={t('issues.share_days', { defaultValue: 'Expires in days (project default)' })}
            className="oe-input oe-input-lg"
          />
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder={t('issues.share_password', { defaultValue: 'Password (optional, 4+ characters)' })}
            aria-label={t('issues.share_password', { defaultValue: 'Password (optional, 4+ characters)' })}
            className="oe-input oe-input-lg"
          />
          <input
            value={label}
            maxLength={255}
            onChange={(e) => setLabel(e.target.value)}
            placeholder={t('issues.share_label', { defaultValue: 'Label, e.g. the guest company' })}
            aria-label={t('issues.share_label', { defaultValue: 'Label, e.g. the guest company' })}
            className="oe-input oe-input-lg"
          />
        </div>
        <Button
          disabled={create.isPending || (password.length > 0 && password.length < 4)}
          onClick={() => create.mutate()}
          icon={<Share2 size={14} />}
        >
          {t('issues.share_create', { defaultValue: 'Create link and copy' })}
        </Button>

        <div className="divide-y divide-border-light rounded-lg border border-border-light">
          {(links.data ?? []).length === 0 && (
            <p className="p-3 text-sm text-content-tertiary">
              {t('issues.share_none', { defaultValue: 'No guest links yet.' })}
            </p>
          )}
          {(links.data ?? []).map((l) => (
            <div key={l.id} className="space-y-2 p-3 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium text-content-primary">
                  {l.label || t('issues.share_untitled', { defaultValue: 'Guest link' })}
                </span>
                <span className="text-xs text-content-tertiary">
                  {t(`issues.perm_${l.permission}`, { defaultValue: l.permission })}
                </span>
                {l.revoked ? (
                  <span className="text-xs text-semantic-error">
                    {t('issues.share_revoked', { defaultValue: 'Revoked' })}
                  </span>
                ) : l.expires_at ? (
                  <span className="text-xs text-content-tertiary">
                    {t('issues.share_expires', { defaultValue: 'Expires' })} <DateDisplay value={l.expires_at} />
                  </span>
                ) : null}
                <span className="text-xs text-content-tertiary">
                  {t('issues.share_opens', { defaultValue: '{{count}} opens', count: l.access_count })}
                </span>
                <div className="ml-auto flex items-center gap-1">
                  {!l.revoked && (
                    <Button variant="ghost" size="sm" icon={<Copy size={12} />} onClick={() => void copyUrl(l)}>
                      {t('issues.share_copy', { defaultValue: 'Copy link' })}
                    </Button>
                  )}
                  <Button variant="ghost" size="sm" onClick={() => setEventsFor(eventsFor === l.id ? null : l.id)}>
                    {t('issues.share_audit', { defaultValue: 'Audit log' })}
                  </Button>
                  {!l.revoked && (
                    <Button variant="ghost" size="sm" onClick={() => revoke.mutate(l.id)}>
                      {t('issues.share_revoke', { defaultValue: 'Revoke' })}
                    </Button>
                  )}
                </div>
              </div>
              {eventsFor === l.id && (
                <ul className="space-y-1 text-xs text-content-secondary">
                  {(events.data ?? []).map((ev) => (
                    <li key={ev.id} className="flex gap-2">
                      <DateDisplay value={ev.created_at} />
                      <span className="font-medium">
                        {t(`issues.share_event_${ev.action}`, { defaultValue: ev.action })}
                      </span>
                      {ev.guest_name && <span>{ev.guest_name}</span>}
                      {ev.guest_email && <span className="text-content-tertiary">{ev.guest_email}</span>}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ))}
        </div>
      </div>
    </WideModal>
  );
}
