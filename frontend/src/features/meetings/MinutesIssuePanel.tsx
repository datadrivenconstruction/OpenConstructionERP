// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// MinutesIssuePanel — what issuing the minutes does, before and after.
// Draft: shows the CDE folder, file name and recipients the issue will use, with
// options to change the folder, notify attendees and record a transmittal.
// Issued: links to the stored document and lists every revision; a correction
// starts a new revision instead of editing the issued one.

import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { AlertTriangle, FileText, FolderOpen, GitBranch } from 'lucide-react';
import { Badge, Button } from '@/shared/ui';
import type { Minutes } from './api';
import {
  cdeContainerLink,
  fetchMinutesIssuePreview,
  fetchMinutesRevisions,
  saveMinutesSettings,
  type MinutesIssueOptions,
} from './minutesCdeApi';

interface Props {
  meetingId: string;
  minutes: Minutes;
  options: MinutesIssueOptions;
  onOptionsChange: (next: MinutesIssueOptions) => void;
  onRevise: () => void;
  reviseBusy: boolean;
}

const inputCls =
  'h-8 w-full rounded-lg border border-border bg-surface-primary px-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-oe-blue/30 focus:border-oe-blue';

export function MinutesIssuePanel({
  meetingId,
  minutes,
  options,
  onOptionsChange,
  onRevise,
  reviseBusy,
}: Props) {
  const { t } = useTranslation();
  const isDraft = minutes.status === 'draft';
  const qc = useQueryClient();
  const saveDefaultMut = useMutation({
    mutationFn: () =>
      saveMinutesSettings(minutes.project_id, {
        folder_template: (options.folder ?? '').trim(),
        distribute_on_issue: options.distribute !== false,
        create_transmittal: options.create_transmittal === true,
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['meeting-minutes-preview', meetingId] }),
  });

  const previewQ = useQuery({
    queryKey: ['meeting-minutes-preview', meetingId, options.folder ?? ''],
    queryFn: () => fetchMinutesIssuePreview(meetingId, options.folder || undefined),
    enabled: isDraft,
    staleTime: 10_000,
  });
  const revisionsQ = useQuery({
    queryKey: ['meeting-minutes-revisions', meetingId, minutes.id, minutes.status],
    queryFn: () => fetchMinutesRevisions(meetingId),
    staleTime: 10_000,
  });
  const revisions = revisionsQ.data ?? [];
  const preview = previewQ.data;

  return (
    <div
      className="rounded-lg border border-border-light bg-surface-secondary/40 p-3 space-y-3"
      data-testid="minutes-issue-panel"
    >
      {isDraft && (
        <div className="space-y-2">
          <div className="flex items-center gap-2 text-sm font-medium text-content-primary">
            <FolderOpen size={14} className="text-oe-blue" />
            {t('meetings.issue_destination', { defaultValue: 'Issuing files the PDF in the project CDE' })}
          </div>
          {preview && (
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs text-content-secondary">
              <dt>{t('meetings.issue_folder', { defaultValue: 'Folder' })}</dt>
              <dd className="font-mono text-content-primary" data-testid="minutes-issue-folder">
                {preview.folder}
              </dd>
              <dt>{t('meetings.issue_file', { defaultValue: 'File' })}</dt>
              <dd className="font-mono text-content-primary">{preview.file_name}</dd>
              <dt>{t('meetings.issue_cde_state', { defaultValue: 'CDE state' })}</dt>
              <dd>
                {t('meetings.issue_shared_for_info', {
                  defaultValue: 'Shared, suitable for information ({{code}})',
                  code: preview.suitability_code,
                })}
              </dd>
              <dt>{t('meetings.issue_recipients', { defaultValue: 'Recipients' })}</dt>
              <dd>{preview.recipients}</dd>
            </dl>
          )}
          {preview && preview.naming_violations.length > 0 && (
            <p className="flex items-start gap-1.5 text-xs text-semantic-warning">
              <AlertTriangle size={13} className="mt-0.5 shrink-0" />
              {t('meetings.issue_naming_warning', {
                defaultValue:
                  'The project numbering scheme does not accept this code. The minutes are filed anyway and the mismatch is recorded.',
              })}
            </p>
          )}
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <label className="text-xs text-content-secondary space-y-1">
              <span>{t('meetings.issue_folder_override', { defaultValue: 'Folder for this issue' })}</span>
              <input
                className={inputCls}
                value={options.folder ?? ''}
                placeholder={preview?.folder_template ?? 'Meetings/{series}'}
                onChange={(e) => onOptionsChange({ ...options, folder: e.target.value })}
                data-testid="minutes-issue-folder-input"
              />
              {(options.folder ?? '').trim() && (
                <button
                  type="button"
                  className="text-oe-blue hover:underline"
                  onClick={() => saveDefaultMut.mutate()}
                  disabled={saveDefaultMut.isPending}
                >
                  {t('meetings.issue_save_default', { defaultValue: 'Use as the project default' })}
                </button>
              )}
            </label>
            <div className="flex flex-col justify-end gap-1 text-xs text-content-secondary">
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={options.distribute !== false}
                  onChange={(e) => onOptionsChange({ ...options, distribute: e.target.checked })}
                />
                {t('meetings.issue_notify', { defaultValue: 'Notify the attendees' })}
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={options.create_transmittal === true}
                  onChange={(e) => onOptionsChange({ ...options, create_transmittal: e.target.checked })}
                />
                {t('meetings.issue_transmittal', { defaultValue: 'Record a transmittal' })}
              </label>
            </div>
          </div>
        </div>
      )}

      {!isDraft && (
        <div className="space-y-2">
          <div className="flex items-center gap-2 flex-wrap text-sm">
            <FileText size={14} className="text-oe-blue" />
            {minutes.cde_container_id ? (
              <Link
                to={cdeContainerLink(minutes.cde_container_id)}
                className="text-oe-blue hover:underline"
                data-testid="minutes-document-link"
              >
                {t('meetings.open_stored_document', { defaultValue: 'Open the stored document in the CDE' })}
              </Link>
            ) : (
              <span className="text-content-tertiary">
                {t('meetings.no_stored_document', { defaultValue: 'No stored document' })}
              </span>
            )}
            {minutes.storage_folder && (
              <span className="font-mono text-xs text-content-secondary">{minutes.storage_folder}</span>
            )}
          </div>
          <Button variant="secondary" size="sm" onClick={onRevise} disabled={reviseBusy}>
            <GitBranch size={14} className="mr-1.5" />
            {t('meetings.revise_minutes', { defaultValue: 'Correct as a new revision' })}
          </Button>
        </div>
      )}

      {revisions.length > 0 && (
        <div className="space-y-1" data-testid="minutes-revisions">
          <div className="text-xs font-medium text-content-secondary">
            {t('meetings.minutes_revisions', { defaultValue: 'Revisions' })}
          </div>
          <ul className="space-y-1">
            {revisions.map((r) => (
              <li key={r.id} className="flex items-center gap-2 text-xs">
                <span className="font-mono w-8">{`R${String(r.revision_number).padStart(2, '0')}`}</span>
                <Badge
                  variant={r.status === 'issued' ? 'success' : r.status === 'draft' ? 'blue' : 'neutral'}
                  size="sm"
                >
                  {r.status === 'issued'
                    ? t('meetings.minutes_status_issued', { defaultValue: 'Issued' })
                    : r.status === 'draft'
                      ? t('meetings.minutes_status_draft', { defaultValue: 'Draft' })
                      : t('meetings.minutes_status_superseded', { defaultValue: 'Superseded' })}
                </Badge>
                {r.cde_revision_code && <span className="font-mono">{r.cde_revision_code}</span>}
                {r.issued_at && (
                  <span className="text-content-tertiary">{r.issued_at.slice(0, 10)}</span>
                )}
                {r.change_summary && (
                  <span className="truncate text-content-secondary">{r.change_summary}</span>
                )}
                {r.cde_container_id && r.document_id && (
                  <Link to={cdeContainerLink(r.cde_container_id)} className="ml-auto text-oe-blue hover:underline">
                    {t('meetings.open_in_cde', { defaultValue: 'CDE' })}
                  </Link>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
