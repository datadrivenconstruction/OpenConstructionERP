// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Grouped digest settings: where the digest goes (mail, bell, chat
 * messengers), how often, at what local hour, quiet hours, timezone,
 * language and the optional AI paragraph. "Send me a test digest" sends one
 * on the chosen channels; "Preview" shows what it would say now.
 * Changes save as soon as they are made, like the matrix below.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Loader2, Send, Eye, Mail } from 'lucide-react';
import { Button } from '@/shared/ui';
import {
  getDigestSettings,
  previewDigest,
  saveDigestSettings,
  sendTestDigest,
  type DigestChannel,
  type DigestPreview,
  type DigestSettings,
  type DigestSettingsPatch,
} from './api';

export const DIGEST_CHANNEL_LABELS: Record<string, string> = {
  email: 'Email',
  inapp: 'In-app',
  telegram: 'Telegram',
  slack: 'Slack',
  teams: 'Teams',
  discord: 'Discord',
  whatsapp: 'WhatsApp',
};

const MESSENGERS = new Set(['telegram', 'slack', 'teams', 'discord', 'whatsapp']);
const HOURS = Array.from({ length: 24 }, (_, h) => h);
const LANGUAGES = ['en', 'de', 'ru', 'fr', 'es'];

function hourLabel(h: number): string {
  return `${String(h).padStart(2, '0')}:00`;
}

export function timeZoneOptions(): string[] {
  try {
    const fn = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf;
    if (fn) return fn('timeZone');
  } catch {
    /* fall through to the short list */
  }
  return ['UTC', 'Europe/London', 'Europe/Berlin', 'Europe/Moscow', 'America/New_York', 'Asia/Dubai'];
}

export function DigestSettingsCard(): JSX.Element {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [preview, setPreview] = useState<DigestPreview | null>(null);
  const [zoneDraft, setZoneDraft] = useState<string | null>(null);

  const settingsQuery = useQuery<DigestSettings>({
    queryKey: ['notifications', 'digest-settings'],
    queryFn: getDigestSettings,
    staleTime: 10_000,
  });

  const save = useMutation({
    mutationFn: (body: DigestSettingsPatch) => saveDigestSettings(body),
    onSuccess: (data) => qc.setQueryData(['notifications', 'digest-settings'], data),
  });
  const previewMut = useMutation({ mutationFn: previewDigest, onSuccess: setPreview });
  const testMut = useMutation({ mutationFn: sendTestDigest, onSuccess: setPreview });

  const s = settingsQuery.data;
  if (settingsQuery.isLoading || !s) {
    return (
      <div className="mb-4 flex items-center text-xs text-content-tertiary">
        <Loader2 className="animate-spin me-2" size={14} />
        {t('common.loading', { defaultValue: 'Loading...' })}
      </div>
    );
  }

  const patch = (body: DigestSettingsPatch) => save.mutate(body);
  const toggleChannel = (ch: DigestChannel) => {
    const next = s.channels.includes(ch) ? s.channels.filter((c) => c !== ch) : [...s.channels, ch];
    patch({ channels: next });
  };
  const hasMessenger = s.channels.some((c) => MESSENGERS.has(c));
  const quietOn = s.quiet_start !== null && s.quiet_end !== null;

  return (
    <section
      className="mb-5 rounded-xl border border-border-light bg-surface-elevated p-4"
      aria-label={t('notifications.grouped_digest.title', { defaultValue: 'Digest' })}
    >
      <div className="flex items-start gap-2">
        <Mail size={16} className="mt-0.5 shrink-0 text-oe-blue" />
        <div className="min-w-0">
          <h3 className="text-sm font-semibold text-content-primary">
            {t('notifications.grouped_digest.title', { defaultValue: 'Digest' })}
          </h3>
          <p className="text-xs text-content-tertiary">
            {t('notifications.grouped_digest.intro', {
              defaultValue:
                'One summary per project instead of many messages: what is assigned to you, approvals waiting, documents published and what is due.',
            })}
          </p>
        </div>
      </div>

      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <label className="inline-flex items-center gap-2 text-sm text-content-primary sm:col-span-2">
          <input
            type="checkbox"
            checked={s.enabled}
            onChange={(e) => patch({ enabled: e.target.checked })}
          />
          {t('notifications.grouped_digest.enabled', { defaultValue: 'Send me a digest' })}
        </label>

        <label className="flex flex-col gap-1 text-xs text-content-secondary">
          {t('notifications.grouped_digest.frequency', { defaultValue: 'Frequency' })}
          <select
            className="oe-select oe-input-sm"
            value={s.frequency}
            onChange={(e) => patch({ frequency: e.target.value as 'hourly' | 'daily' })}
          >
            <option value="daily">
              {t('notifications.grouped_digest.freq_daily', { defaultValue: 'Daily' })}
            </option>
            <option value="hourly">
              {t('notifications.grouped_digest.freq_hourly', { defaultValue: 'Hourly' })}
            </option>
          </select>
        </label>

        <label className="flex flex-col gap-1 text-xs text-content-secondary">
          {t('notifications.grouped_digest.send_hour', { defaultValue: 'Daily at (local time)' })}
          <select
            className="oe-select oe-input-sm"
            value={s.send_hour}
            disabled={s.frequency === 'hourly'}
            onChange={(e) => patch({ send_hour: Number(e.target.value) })}
          >
            {HOURS.map((h) => (
              <option key={h} value={h}>
                {hourLabel(h)}
              </option>
            ))}
          </select>
        </label>

        <fieldset className="sm:col-span-2">
          <legend className="mb-1 text-xs text-content-secondary">
            {t('notifications.grouped_digest.channels', { defaultValue: 'Deliver to' })}
          </legend>
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            {(s.available_channels.length ? s.available_channels : (['email', 'inapp'] as DigestChannel[])).map(
              (ch) => (
                <label key={ch} className="inline-flex items-center gap-1.5 text-xs text-content-secondary">
                  <input
                    type="checkbox"
                    checked={s.channels.includes(ch)}
                    onChange={() => toggleChannel(ch)}
                    aria-label={`digest channel ${ch}`}
                  />
                  {t(`notifications.grouped_digest.channel_${ch}`, {
                    defaultValue: DIGEST_CHANNEL_LABELS[ch] ?? ch,
                  })}
                </label>
              ),
            )}
          </div>
          {hasMessenger && (
            <p className="mt-1 text-2xs text-content-quaternary">
              {t('notifications.grouped_digest.channels_hint', {
                defaultValue: 'Chat messengers post through your connector.',
              })}{' '}
              <Link to="/integrations" className="text-oe-blue hover:underline">
                {t('notifications.preferences.manage_integrations', { defaultValue: 'Manage integrations' })}
              </Link>
            </p>
          )}
        </fieldset>

        <div className="flex flex-col gap-1 text-xs text-content-secondary">
          <label className="inline-flex items-center gap-2">
            <input
              type="checkbox"
              checked={quietOn}
              onChange={(e) =>
                patch(e.target.checked ? { quiet_start: 22, quiet_end: 7 } : { quiet_start: null, quiet_end: null })
              }
              aria-label={t('notifications.grouped_digest.quiet_hours', { defaultValue: 'Quiet hours (no digest)' })}
            />
            {t('notifications.grouped_digest.quiet_hours', { defaultValue: 'Quiet hours (no digest)' })}
          </label>
          {quietOn && (
            <div className="flex items-center gap-2">
              <select
                className="oe-select oe-input-sm"
                value={s.quiet_start ?? 22}
                onChange={(e) => patch({ quiet_start: Number(e.target.value) })}
                aria-label={t('notifications.grouped_digest.quiet_from', { defaultValue: 'Quiet hours start' })}
              >
                {HOURS.map((h) => (
                  <option key={h} value={h}>
                    {hourLabel(h)}
                  </option>
                ))}
              </select>
              <span>{t('notifications.grouped_digest.quiet_to', { defaultValue: 'to' })}</span>
              <select
                className="oe-select oe-input-sm"
                value={s.quiet_end ?? 7}
                onChange={(e) => patch({ quiet_end: Number(e.target.value) })}
                aria-label={t('notifications.grouped_digest.quiet_until', { defaultValue: 'Quiet hours end' })}
              >
                {HOURS.map((h) => (
                  <option key={h} value={h}>
                    {hourLabel(h)}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>

        <label className="flex flex-col gap-1 text-xs text-content-secondary">
          {t('notifications.grouped_digest.timezone', { defaultValue: 'Time zone' })}
          <input
            className="oe-input oe-input-sm"
            list="digest-timezones"
            value={zoneDraft ?? s.timezone ?? ''}
            placeholder={s.profile_timezone ?? 'UTC'}
            onChange={(e) => setZoneDraft(e.target.value)}
            onBlur={() => {
              const v = (zoneDraft ?? s.timezone ?? '').trim();
              setZoneDraft(null);
              if (v === (s.timezone ?? '')) return;
              if (v === '' || timeZoneOptions().includes(v)) patch({ timezone: v === '' ? null : v });
            }}
          />
          <datalist id="digest-timezones">
            {timeZoneOptions().map((z) => (
              <option key={z} value={z} />
            ))}
          </datalist>
        </label>

        <label className="flex flex-col gap-1 text-xs text-content-secondary">
          {t('notifications.grouped_digest.language', { defaultValue: 'Language' })}
          <select
            className="oe-select oe-input-sm"
            value={s.locale ?? ''}
            onChange={(e) => patch({ locale: e.target.value === '' ? null : e.target.value })}
          >
            <option value="">
              {t('notifications.grouped_digest.language_profile', { defaultValue: 'Same as my profile' })}
            </option>
            {LANGUAGES.map((l) => (
              <option key={l} value={l}>
                {l.toUpperCase()}
              </option>
            ))}
          </select>
        </label>

        <label className="inline-flex items-start gap-2 text-xs text-content-secondary sm:col-span-2">
          <input
            type="checkbox"
            checked={s.ai_summary}
            onChange={(e) => patch({ ai_summary: e.target.checked })}
            aria-label={t('notifications.grouped_digest.ai_summary', { defaultValue: 'Add an AI summary on top' })}
          />
          <span>
            {t('notifications.grouped_digest.ai_summary', {
              defaultValue: 'Add an AI summary on top',
            })}
            <span className="block text-2xs text-content-quaternary">
              {t('notifications.grouped_digest.ai_hint', {
                defaultValue:
                  'A suggestion, labelled as such. The list below it is always complete. Needs an AI provider in your settings.',
              })}
            </span>
          </span>
        </label>
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Button variant="secondary" size="sm" onClick={() => previewMut.mutate()} disabled={previewMut.isPending}>
          <Eye size={14} className="me-1.5" />
          {t('notifications.grouped_digest.preview', { defaultValue: 'Preview' })}
        </Button>
        <Button
          variant="secondary"
          size="sm"
          onClick={() => testMut.mutate()}
          disabled={testMut.isPending || s.channels.length === 0}
        >
          <Send size={14} className="me-1.5" />
          {t('notifications.grouped_digest.send_test', { defaultValue: 'Send me a test digest' })}
        </Button>
        {save.isError && (
          <span className="text-xs text-semantic-error">
            {t('notifications.preferences.save_error', {
              defaultValue: 'Could not save preference - please try again.',
            })}
          </span>
        )}
        {testMut.isError && (
          <span className="text-xs text-semantic-error">
            {t('notifications.grouped_digest.test_failed', { defaultValue: 'The test digest could not be sent.' })}
          </span>
        )}
      </div>

      {preview && (
        <div className="mt-3 rounded-lg border border-border-light bg-surface-secondary/50 p-3">
          {preview.sent !== null && (
            <p className="mb-2 text-xs text-content-secondary" role="status">
              {preview.sent
                ? t('notifications.grouped_digest.test_sent', { defaultValue: 'Test digest sent.' })
                : t('notifications.grouped_digest.test_not_sent', {
                    defaultValue: 'No channel accepted the test digest. Check your connectors.',
                  })}
            </p>
          )}
          <div className="text-xs font-medium text-content-primary">{preview.subject}</div>
          <pre className="mt-1 max-h-72 overflow-auto whitespace-pre-wrap text-xs text-content-secondary">
            {preview.text ||
              t('notifications.grouped_digest.preview_empty', { defaultValue: 'Nothing to report right now.' })}
          </pre>
        </div>
      )}
    </section>
  );
}
