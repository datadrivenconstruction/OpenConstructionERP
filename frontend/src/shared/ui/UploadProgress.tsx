// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * One progress card for every file upload that is followed by server work
 * (PDF parse, CAD conversion, BIM geometry).
 *
 * Upload phase: real bytes, percent, speed and time left, with Cancel.
 * Processing phase: the named stages the server reports; a real percent only
 * when the caller has one, otherwise an animated indeterminate bar with the
 * elapsed time. It never invents a percent.
 */

import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, Check, Loader2, RotateCw, X } from 'lucide-react';
import clsx from 'clsx';
import { fmtFixed } from '@/shared/lib/formatters';
import { formatDuration } from '@/shared/lib/duration';
import { ReportProblemButton } from './CommunityLinks';

export type UploadPhase = 'uploading' | 'processing' | 'done' | 'error';

export interface UploadStage {
  id: string;
  label: string;
}

export interface UploadProgressProps {
  filename: string;
  phase: UploadPhase;
  loaded?: number;
  total?: number;
  speedBps?: number | null;
  etaS?: number | null;
  /** Server stages in order, and the one running now. */
  stages?: readonly UploadStage[];
  currentStage?: string;
  /** Real percent of the processing phase, only when the server reports one. */
  processingPercent?: number | null;
  /** When the server began working (ms since epoch); drives the elapsed line. */
  startedAt?: number | null;
  error?: string | null;
  /** One extra status line, for example that an automatic retry is waiting. */
  note?: string | null;
  onCancel?: () => void;
  onRetry?: () => void;
  onDismiss?: () => void;
  /** `compact` is a two-line row for docks and menus. */
  variant?: 'full' | 'compact';
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${fmtFixed(bytes / 1024, 1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${fmtFixed(bytes / (1024 * 1024), 1)} MB`;
  return `${fmtFixed(bytes / (1024 * 1024 * 1024), 1)} GB`;
}

export function UploadProgress({
  filename,
  phase,
  loaded = 0,
  total = 0,
  speedBps = null,
  etaS = null,
  stages,
  currentStage,
  processingPercent = null,
  startedAt = null,
  error = null,
  note = null,
  onCancel,
  onRetry,
  onDismiss,
  variant = 'full',
}: UploadProgressProps) {
  const { t } = useTranslation();
  const [, setTick] = useState(0);
  useEffect(() => {
    if (phase !== 'processing' || !startedAt) return;
    const iv = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(iv);
  }, [phase, startedAt]);

  const uploadPercent = total > 0 ? Math.min(100, Math.round((loaded / total) * 100)) : 0;
  const hasProcessingPercent = processingPercent != null && Number.isFinite(processingPercent);
  const determinate = phase === 'uploading' || phase === 'done' || phase === 'error' || hasProcessingPercent;
  const percent =
    phase === 'uploading'
      ? uploadPercent
      : phase === 'processing'
        ? Math.max(0, Math.min(100, Math.round(processingPercent ?? 0)))
        : phase === 'done'
          ? 100
          : uploadPercent;

  const elapsedS = startedAt ? Math.max(0, Math.round((Date.now() - startedAt) / 1000)) : 0;
  const elapsed = formatDuration(t, elapsedS, 's', { parts: 2, empty: '0s' });

  const stageList = stages ?? [];
  const stageIndex = Math.max(0, stageList.findIndex((s) => s.id === currentStage));
  const stageLabel = stageList[stageIndex]?.label;

  const phaseLabel =
    phase === 'uploading'
      ? t('upload_progress.uploading', { defaultValue: 'Uploading' })
      : phase === 'processing'
        ? (stageLabel ?? t('upload_progress.processing', { defaultValue: 'Processing on the server' }))
        : phase === 'done'
          ? t('upload_progress.done', { defaultValue: 'Done' })
          : t('upload_progress.failed', { defaultValue: 'Failed' });

  const bytesLine =
    phase === 'uploading' && total > 0
      ? [
          t('upload_progress.of_size', {
            defaultValue: '{{loaded}} of {{total}}',
            loaded: formatBytes(loaded),
            total: formatBytes(total),
          }),
          speedBps
            ? t('upload_progress.speed', { defaultValue: '{{speed}}/s', speed: formatBytes(Math.round(speedBps)) })
            : null,
          etaS ? t('upload_progress.eta', { defaultValue: '{{eta}} left', eta: formatDuration(t, etaS, 's', { parts: 2 }) }) : null,
        ]
          .filter(Boolean)
          .join(' · ')
      : null;

  const elapsedLine =
    phase === 'processing' && startedAt
      ? t('upload_progress.elapsed', { defaultValue: 'Working for {{elapsed}}', elapsed })
      : null;

  const barTone = phase === 'error' ? 'bg-semantic-error' : phase === 'done' ? 'bg-semantic-success' : 'bg-oe-blue';
  const valueText = determinate
    ? `${phaseLabel}, ${percent}%`
    : `${phaseLabel}${elapsedLine ? `, ${elapsedLine}` : ''}`;

  const bar = (
    <div
      role="progressbar"
      aria-label={t('upload_progress.aria_label', { defaultValue: 'Progress of {{name}}', name: filename })}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={determinate ? percent : undefined}
      aria-valuetext={valueText}
      aria-busy={phase === 'uploading' || phase === 'processing'}
      className="relative h-1.5 w-full overflow-hidden rounded-full bg-surface-tertiary"
    >
      {determinate ? (
        <div className={clsx('h-full rounded-full transition-all duration-300', barTone)} style={{ width: `${percent}%` }} />
      ) : (
        <div
          data-testid="upload-progress-indeterminate"
          className="absolute inset-y-0 w-1/4 rounded-full bg-oe-blue/80 motion-reduce:w-full motion-reduce:animate-pulse"
          style={{ animation: 'indeterminate 1.4s ease-in-out infinite' }}
        />
      )}
    </div>
  );

  const actions = (
    <div className="flex shrink-0 items-center gap-1">
      {phase === 'uploading' && onCancel && (
        <button
          type="button"
          onClick={onCancel}
          className="rounded px-1.5 py-0.5 text-2xs font-medium text-content-secondary hover:bg-surface-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
        >
          {t('upload_progress.cancel', { defaultValue: 'Cancel' })}
        </button>
      )}
      {phase === 'error' && onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-2xs font-medium text-oe-blue hover:bg-oe-blue/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
        >
          <RotateCw size={10} aria-hidden="true" />
          {t('upload_progress.retry', { defaultValue: 'Retry' })}
        </button>
      )}
      {(phase === 'done' || phase === 'error') && onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          aria-label={t('upload_progress.dismiss', { defaultValue: 'Dismiss' })}
          className="rounded p-0.5 text-content-quaternary hover:bg-surface-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
        >
          <X size={12} aria-hidden="true" />
        </button>
      )}
    </div>
  );

  return (
    <div className="space-y-1.5" data-testid="upload-progress" data-phase={phase}>
      <div className="flex items-center gap-2">
        <span className="shrink-0" aria-hidden="true">
          {phase === 'done' ? (
            <Check size={14} className="text-semantic-success" />
          ) : phase === 'error' ? (
            <AlertTriangle size={14} className="text-semantic-error" />
          ) : (
            <Loader2 size={14} className="animate-spin text-oe-blue" />
          )}
        </span>
        <p className="min-w-0 flex-1 truncate text-xs font-medium text-content-primary" title={filename}>
          {filename}
        </p>
        {total > 0 && phase === 'uploading' && (
          <span className="text-2xs font-semibold tabular-nums text-oe-blue">{percent}%</span>
        )}
        {actions}
      </div>

      {bar}

      <p className="text-2xs text-content-secondary" data-testid="upload-progress-status">
        {phaseLabel}
        {phase === 'processing' && hasProcessingPercent ? ` · ${percent}%` : ''}
        {bytesLine ? ` · ${bytesLine}` : ''}
        {elapsedLine ? ` · ${elapsedLine}` : ''}
      </p>

      {note && (
        <p className="text-2xs text-semantic-warning" data-testid="upload-progress-note">
          {note}
        </p>
      )}

      {phase === 'processing' && variant === 'full' && stageList.length > 1 && (
        <ol className="flex flex-wrap gap-1.5" data-testid="upload-progress-stages">
          {stageList.map((s, i) => (
            <li
              key={s.id}
              aria-current={i === stageIndex ? 'step' : undefined}
              className={clsx(
                'rounded-full border px-2 py-0.5 text-2xs',
                i < stageIndex && 'border-semantic-success/30 bg-semantic-success/10 text-semantic-success',
                i === stageIndex && 'border-oe-blue/30 bg-oe-blue/10 text-oe-blue',
                i > stageIndex && 'border-border-light text-content-quaternary',
              )}
            >
              {s.label}
            </li>
          ))}
        </ol>
      )}

      {phase === 'error' && (
        <p className="text-2xs text-semantic-error" role="alert">
          {error || t('upload_progress.failed', { defaultValue: 'Failed' })}
        </p>
      )}

      {variant === 'full' && phase === 'error' && (
        <ReportProblemButton message={error} context="Upload" size="sm" />
      )}

      {variant === 'full' && (phase === 'uploading' || phase === 'processing') && (
        <p className="text-2xs leading-relaxed text-content-tertiary">
          {phase === 'uploading'
            ? t('upload_progress.keep_open', {
                defaultValue: 'Keep this tab open until the upload reaches 100%.',
              })
            : t('upload_progress.may_leave', {
                defaultValue:
                  'The server is working on its own. You can leave this page; the file appears in the list when it is done.',
              })}
        </p>
      )}
    </div>
  );
}
