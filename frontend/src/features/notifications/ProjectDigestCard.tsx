// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Project digest: the active project posts its digest to a team chat
 * (Slack, Teams, Telegram, Discord, WhatsApp room) set up as a connector
 * scoped to that project on the Integrations page.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { MessagesSquare, Send } from 'lucide-react';
import { Button } from '@/shared/ui';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { timeZoneOptions } from './DigestSettingsCard';
import {
  getProjectDigest,
  saveProjectDigest,
  sendTestProjectDigest,
  type DigestPreview,
  type ProjectDigest,
  type ProjectDigestPatch,
} from './api';

const HOURS = Array.from({ length: 24 }, (_, h) => h);
const LANGUAGES = ['en', 'de', 'ru', 'fr', 'es'];

export function ProjectDigestCard(): JSX.Element | null {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const projectId = useProjectContextStore((s) => s.activeProjectId);
  const projectName = useProjectContextStore((s) => s.activeProjectName);
  const [result, setResult] = useState<DigestPreview | null>(null);
  const [zoneDraft, setZoneDraft] = useState<string | null>(null);

  const key = ['notifications', 'project-digest', projectId];
  const query = useQuery<ProjectDigest>({
    queryKey: key,
    queryFn: () => getProjectDigest(projectId as string),
    enabled: !!projectId,
    staleTime: 10_000,
  });
  const save = useMutation({
    mutationFn: (body: ProjectDigestPatch) => saveProjectDigest(projectId as string, body),
    onSuccess: (data) => qc.setQueryData(key, data),
  });
  const test = useMutation({
    mutationFn: () => sendTestProjectDigest(projectId as string),
    onSuccess: setResult,
  });

  if (!projectId) return null;
  const d = query.data;
  if (!d) return null;

  const toggle = (id: string) => {
    const next = d.integration_ids.includes(id)
      ? d.integration_ids.filter((i) => i !== id)
      : [...d.integration_ids, id];
    save.mutate({ integration_ids: next });
  };

  return (
    <section
      className="mb-5 rounded-xl border border-border-light bg-surface-elevated p-4"
      aria-label={t('notifications.grouped_digest.project_title', { defaultValue: 'Project digest' })}
    >
      <div className="flex items-start gap-2">
        <MessagesSquare size={16} className="mt-0.5 shrink-0 text-oe-blue" />
        <div className="min-w-0">
          <h3 className="text-sm font-semibold text-content-primary">
            {t('notifications.grouped_digest.project_title', { defaultValue: 'Project digest' })}
            {projectName ? ` - ${projectName}` : ''}
          </h3>
          <p className="text-xs text-content-tertiary">
            {t('notifications.grouped_digest.project_intro', {
              defaultValue: 'Post this project\'s digest to its team chat, so the whole team sees it.',
            })}
          </p>
        </div>
      </div>

      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <label className="inline-flex items-center gap-2 text-sm text-content-primary sm:col-span-2">
          <input
            type="checkbox"
            checked={d.enabled}
            onChange={(e) => save.mutate({ enabled: e.target.checked })}
            aria-label={t('notifications.grouped_digest.project_enabled', { defaultValue: 'Post the project digest' })}
          />
          {t('notifications.grouped_digest.project_enabled', { defaultValue: 'Post the project digest' })}
        </label>

        <label className="flex flex-col gap-1 text-xs text-content-secondary">
          {t('notifications.grouped_digest.frequency', { defaultValue: 'Frequency' })}
          <select
            className="oe-select oe-input-sm"
            value={d.frequency}
            onChange={(e) => save.mutate({ frequency: e.target.value as 'hourly' | 'daily' })}
          >
            <option value="daily">{t('notifications.grouped_digest.freq_daily', { defaultValue: 'Daily' })}</option>
            <option value="hourly">{t('notifications.grouped_digest.freq_hourly', { defaultValue: 'Hourly' })}</option>
          </select>
        </label>

        <label className="flex flex-col gap-1 text-xs text-content-secondary">
          {t('notifications.grouped_digest.send_hour', { defaultValue: 'Daily at (local time)' })}
          <select
            className="oe-select oe-input-sm"
            value={d.send_hour}
            disabled={d.frequency === 'hourly'}
            onChange={(e) => save.mutate({ send_hour: Number(e.target.value) })}
          >
            {HOURS.map((h) => (
              <option key={h} value={h}>
                {`${String(h).padStart(2, '0')}:00`}
              </option>
            ))}
          </select>
        </label>

        <label className="flex flex-col gap-1 text-xs text-content-secondary">
          {t('notifications.grouped_digest.timezone', { defaultValue: 'Time zone' })}
          <input
            className="oe-input oe-input-sm"
            list="project-digest-timezones"
            value={zoneDraft ?? d.timezone}
            onChange={(e) => setZoneDraft(e.target.value)}
            onBlur={() => {
              const v = (zoneDraft ?? d.timezone).trim();
              setZoneDraft(null);
              if (v !== d.timezone && timeZoneOptions().includes(v)) save.mutate({ timezone: v });
            }}
          />
          <datalist id="project-digest-timezones">
            {timeZoneOptions().map((z) => (
              <option key={z} value={z} />
            ))}
          </datalist>
        </label>

        <label className="flex flex-col gap-1 text-xs text-content-secondary">
          {t('notifications.grouped_digest.language', { defaultValue: 'Language' })}
          <select
            className="oe-select oe-input-sm"
            value={d.locale}
            onChange={(e) => save.mutate({ locale: e.target.value })}
          >
            {LANGUAGES.map((l) => (
              <option key={l} value={l}>
                {l.toUpperCase()}
              </option>
            ))}
          </select>
        </label>

        <fieldset className="sm:col-span-2">
          <legend className="mb-1 text-xs text-content-secondary">
            {t('notifications.grouped_digest.project_connectors', { defaultValue: 'Post to' })}
          </legend>
          {d.connectors.length === 0 ? (
            <p className="text-2xs text-content-quaternary">
              {t('notifications.grouped_digest.project_no_connectors', {
                defaultValue: 'No team-chat connector is set up for this project yet.',
              })}{' '}
              <Link to="/integrations" className="text-oe-blue hover:underline">
                {t('notifications.preferences.manage_integrations', { defaultValue: 'Manage integrations' })}
              </Link>
            </p>
          ) : (
            <div className="flex flex-wrap gap-x-4 gap-y-1">
              {d.connectors.map((c) => (
                <label key={c.id} className="inline-flex items-center gap-1.5 text-xs text-content-secondary">
                  <input
                    type="checkbox"
                    checked={d.integration_ids.includes(c.id)}
                    onChange={() => toggle(c.id)}
                    aria-label={`project connector ${c.name}`}
                  />
                  {c.name} ({c.type})
                </label>
              ))}
            </div>
          )}
        </fieldset>

        <label className="inline-flex items-center gap-2 text-xs text-content-secondary sm:col-span-2">
          <input
            type="checkbox"
            checked={d.ai_summary}
            onChange={(e) => save.mutate({ ai_summary: e.target.checked })}
            aria-label={t('notifications.grouped_digest.ai_summary', { defaultValue: 'Add an AI summary on top' })}
          />
          {t('notifications.grouped_digest.ai_summary', { defaultValue: 'Add an AI summary on top' })}
        </label>
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Button
          variant="secondary"
          size="sm"
          onClick={() => test.mutate()}
          disabled={test.isPending || d.integration_ids.length === 0}
        >
          <Send size={14} className="me-1.5" />
          {t('notifications.grouped_digest.project_send_test', { defaultValue: 'Post a test digest' })}
        </Button>
        {result && (
          <span className="text-xs text-content-secondary" role="status">
            {result.sent
              ? t('notifications.grouped_digest.test_sent', { defaultValue: 'Test digest sent.' })
              : t('notifications.grouped_digest.test_not_sent', {
                  defaultValue: 'No channel accepted the test digest. Check your connectors.',
                })}
          </span>
        )}
        {(save.isError || test.isError) && (
          <span className="text-xs text-semantic-error">
            {t('notifications.preferences.save_error', {
              defaultValue: 'Could not save preference - please try again.',
            })}
          </span>
        )}
      </div>
    </section>
  );
}
