// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * One-line state of a file the server is working on, for document lists:
 * waiting its turn, working on a named stage with the elapsed time, or failed
 * with the reason and a retry when the file is still at hand.
 */

import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, Clock, Loader2, RotateCw } from 'lucide-react';
import clsx from 'clsx';
import { formatDuration } from '@/shared/lib/duration';

export type ProcessingState = 'queued' | 'processing' | 'error';

export interface ProcessingBadgeProps {
  state: ProcessingState;
  /** Server stage id: `queued`, `parsing`, `converting` and so on. */
  stage?: string | null;
  /** ISO time the server began working on the file. */
  startedAt?: string | null;
  /** Stable reason code from the server (`interrupted`, `unreadable`). */
  errorCode?: string | null;
  /** Jobs ahead of this one in the server queue, when the server knows it. */
  queueAhead?: number | null;
  onRetry?: () => void;
}

export function ProcessingBadge({ state, stage, startedAt, errorCode, queueAhead, onRetry }: ProcessingBadgeProps) {
  const { t } = useTranslation();
  const [, setTick] = useState(0);
  useEffect(() => {
    if (state !== 'processing' || !startedAt) return;
    const iv = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(iv);
  }, [state, startedAt]);

  const began = startedAt ? Date.parse(startedAt) : NaN;
  const elapsedS = Number.isFinite(began) ? Math.max(0, Math.round((Date.now() - began) / 1000)) : null;
  const elapsed = elapsedS == null ? '' : formatDuration(t, elapsedS, 's', { parts: 2, empty: '0s' });

  const stageLabel =
    stage === 'parsing' || stage === 'parse'
      ? t('upload_progress.stage_parse', { defaultValue: 'Reading pages and text' })
      : stage === 'converting' || stage === 'convert'
        ? t('upload_progress.stage_convert', { defaultValue: 'Converting the file' })
        : t('upload_progress.processing', { defaultValue: 'Processing on the server' });

  const reason =
    errorCode === 'interrupted'
      ? t('upload_progress.error_interrupted', { defaultValue: 'Processing was interrupted. Upload the file again.' })
      : errorCode === 'unreadable'
        ? t('upload_progress.error_unreadable', { defaultValue: 'The file could not be read.' })
        : t('upload_progress.failed', { defaultValue: 'Failed' });

  const text =
    state === 'queued'
      ? queueAhead != null && queueAhead > 0
        ? t('upload_progress.status_queued_ahead', { defaultValue: 'Queued ({{count}} ahead)', count: queueAhead })
        : t('upload_progress.status_queued', { defaultValue: 'Waiting for its turn' })
      : state === 'processing'
        ? [stageLabel, elapsed ? t('upload_progress.elapsed', { defaultValue: 'Working for {{elapsed}}', elapsed }) : null]
            .filter(Boolean)
            .join(' · ')
        : reason;

  return (
    <span
      role="status"
      data-testid="processing-badge"
      data-state={state}
      className={clsx(
        'inline-flex max-w-full items-center gap-1.5 rounded-full border px-2 py-0.5 text-2xs font-medium',
        state === 'error'
          ? 'border-semantic-error/30 bg-semantic-error-bg text-semantic-error'
          : 'border-oe-blue/30 bg-oe-blue-subtle text-oe-blue-text',
      )}
    >
      {state === 'queued' ? (
        <Clock size={11} aria-hidden="true" />
      ) : state === 'processing' ? (
        <Loader2 size={11} className="animate-spin" aria-hidden="true" />
      ) : (
        <AlertTriangle size={11} aria-hidden="true" />
      )}
      <span className="truncate">{text}</span>
      {state === 'error' && onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="inline-flex items-center gap-0.5 rounded font-semibold underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
        >
          <RotateCw size={10} aria-hidden="true" />
          {t('upload_progress.retry', { defaultValue: 'Retry' })}
        </button>
      )}
    </span>
  );
}
