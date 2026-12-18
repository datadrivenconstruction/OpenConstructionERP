// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Named stages of a CAD/BIM conversion with the current one highlighted,
 * finished ones ticked and, for the long step, the elapsed time against the
 * server's time limit. Used by the BIM upload dock, the model overlay and the
 * DWG takeoff card so all three read the same way.
 */

import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, Loader2 } from 'lucide-react';
import clsx from 'clsx';
import { formatDuration } from '@/shared/lib/duration';
import { formatBytes } from '@/shared/ui/UploadProgress';
import {
  estimateConversionSeconds,
  limitMinutes,
  readConversionHistory,
  stageStates,
  stageText,
  type ConversionStageId,
} from '@/shared/lib/conversionStages';

export interface ConversionStagesProps {
  stages: readonly ConversionStageId[];
  current: ConversionStageId;
  /** Upper-case file format, for example `RVT`. */
  format?: string;
  /** When the conversion began (ms since epoch); drives the elapsed line. */
  startedAt?: number | null;
  /** Server time limit for one conversion, in seconds. */
  limitS?: number | null;
  /** Real upload percent, shown while the upload stage is current. */
  uploadPercent?: number | null;
  /** Bytes sent, speed and time left, shown under the bar while uploading. */
  uploadDetail?: { loaded?: number; total?: number; speedBps?: number | null; etaS?: number | null } | null;
  /** Size of the file being converted; with local history it gives an expected duration. */
  fileBytes?: number | null;
  /** `compact` is one line for a small dock; `full` lists every stage. */
  variant?: 'full' | 'compact';
}

export function ConversionStages({
  stages,
  current,
  format,
  startedAt,
  limitS,
  uploadPercent,
  uploadDetail,
  fileBytes,
  variant = 'full',
}: ConversionStagesProps) {
  const { t } = useTranslation();
  const [, setTick] = useState(0);
  useEffect(() => {
    if (!startedAt) return;
    const iv = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(iv);
  }, [startedAt]);

  const states = stageStates(stages, current);
  const at = Math.max(0, stages.indexOf(current));
  const minutes = limitMinutes(limitS);
  const elapsedS = startedAt ? Math.max(0, Math.round((Date.now() - startedAt) / 1000)) : 0;
  const elapsed = startedAt ? formatDuration(t, elapsedS, 's', { parts: 2, empty: '0s' }) : '';
  const share = Math.min(100, (elapsedS / (minutes * 60)) * 100);
  const isUpload = current === 'upload';
  const percent = Math.max(0, Math.min(100, Math.round(uploadPercent ?? 0)));
  const longStep = current === 'convert' || current === 'model3d' || current === 'table' || current === 'entities' || current === 'layers';
  const history = useMemo(() => readConversionHistory(), []);
  const estimateS = fileBytes ? estimateConversionSeconds(fileBytes, history) : null;
  const expectLine = startedAt && !isUpload && longStep ? (
    <p className="text-2xs text-content-tertiary" data-testid="conversion-expect">
      {estimateS
        ? t('conv.expected_from_history', {
            defaultValue: 'Expected about {{estimate}} (from {{count}} earlier conversions here).',
            estimate: formatDuration(t, estimateS, 's', { parts: 2 }),
            count: history.length,
          })
        : null}
      {estimateS ? ' ' : null}
      {t('conv.keep_working', { defaultValue: 'You can keep working elsewhere; it continues in the background.' })}
    </p>
  ) : null;

  const detail = isUpload && uploadDetail && uploadDetail.total
    ? [
        t('upload_progress.of_size', {
          defaultValue: '{{loaded}} of {{total}}',
          loaded: formatBytes(uploadDetail.loaded ?? 0),
          total: formatBytes(uploadDetail.total),
        }),
        uploadDetail.speedBps
          ? t('upload_progress.speed', { defaultValue: '{{speed}}/s', speed: formatBytes(Math.round(uploadDetail.speedBps)) })
          : null,
        uploadDetail.etaS
          ? t('upload_progress.eta', { defaultValue: '{{eta}} left', eta: formatDuration(t, uploadDetail.etaS, 's', { parts: 2 }) })
          : null,
      ]
        .filter(Boolean)
        .join(' · ')
    : null;

  const timeLine = startedAt && !isUpload ? (
    <p className="text-2xs text-content-tertiary tabular-nums" data-testid="conversion-elapsed">
      {t('conv.elapsed_of_limit', {
        defaultValue: 'Running for {{elapsed}}. One conversion may take up to {{minutes}} minutes.',
        elapsed,
        minutes,
      })}
    </p>
  ) : null;

  const bar = (
    <div
      className="h-1.5 w-full rounded-full bg-surface-tertiary overflow-hidden"
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={isUpload ? percent : undefined}
      aria-label={t('conv.progress_label', { defaultValue: 'Conversion progress' })}
    >
      {isUpload ? (
        <div className="h-full rounded-full bg-oe-blue transition-all duration-300" style={{ width: `${percent}%` }} />
      ) : (
        <div
          className={clsx(
            'h-full rounded-full transition-all duration-500',
            share > 80 ? 'bg-semantic-warning' : 'bg-oe-blue/70',
          )}
          style={{ width: `${Math.max(4, share)}%` }}
        />
      )}
    </div>
  );

  if (variant === 'compact') {
    const text = stageText(t, current, { format });
    return (
      <div className="space-y-1" data-testid="conversion-stages-compact">
        {bar}
        <p className="text-2xs font-medium text-content-secondary">
          {t('conv.step_of', { defaultValue: 'Step {{step}} of {{total}}', step: at + 1, total: stages.length })}
          {' · '}
          {text.label}
          {isUpload ? ` · ${percent}%` : ''}
        </p>
        {detail && <p className="text-2xs text-content-quaternary tabular-nums" data-testid="conversion-upload-detail">{detail}</p>}
        {startedAt && !isUpload && (
          <p className="text-2xs text-content-quaternary tabular-nums">
            {t('conv.elapsed_short', { defaultValue: '{{elapsed}} of up to {{minutes}} min', elapsed, minutes })}
          </p>
        )}
        {longStep && <p className="text-2xs text-content-quaternary">{text.hint}</p>}
        {expectLine}
      </div>
    );
  }

  return (
    <div className="space-y-3" data-testid="conversion-stages">
      <ol className="space-y-1.5">
        {stages.map((id, i) => {
          const state = states[i]!;
          const text = stageText(t, id, { format });
          return (
            <li
              key={id}
              data-state={state}
              aria-current={state === 'current' ? 'step' : undefined}
              className={clsx(
                'flex items-start gap-3 rounded-lg border px-3 py-2 text-start transition-colors',
                state === 'current' ? 'border-oe-blue/25 bg-oe-blue/5' : 'border-transparent',
              )}
            >
              <span
                className={clsx(
                  'mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-2xs font-semibold',
                  state === 'done' && 'bg-semantic-success/15 text-semantic-success',
                  state === 'current' && 'bg-oe-blue/15 text-oe-blue',
                  state === 'pending' && 'bg-surface-secondary text-content-quaternary',
                )}
              >
                {state === 'done' ? (
                  <Check size={12} aria-hidden="true" />
                ) : state === 'current' ? (
                  <Loader2 size={12} className="animate-spin" aria-hidden="true" />
                ) : (
                  i + 1
                )}
              </span>
              <span className="min-w-0 flex-1">
                <span
                  className={clsx(
                    'block text-xs font-medium leading-tight',
                    state === 'pending' ? 'text-content-quaternary' : 'text-content-primary',
                  )}
                >
                  {text.label}
                  <span className="sr-only">
                    {' - '}
                    {state === 'done'
                      ? t('conv.state_done', { defaultValue: 'done' })
                      : state === 'current'
                        ? t('conv.state_current', { defaultValue: 'in progress' })
                        : t('conv.state_pending', { defaultValue: 'waiting' })}
                  </span>
                  {state === 'current' && isUpload && (
                    <span className="ms-2 text-oe-blue tabular-nums">{percent}%</span>
                  )}
                </span>
                {state === 'current' && (
                  <span className="mt-1 block space-y-1.5">
                    <span className="block text-2xs leading-snug text-content-tertiary">{text.hint}</span>
                    {(isUpload || longStep) && bar}
                    {detail && (
                      <span className="block text-2xs text-content-quaternary tabular-nums" data-testid="conversion-upload-detail">
                        {detail}
                      </span>
                    )}
                    {timeLine}
                    {expectLine}
                  </span>
                )}
              </span>
            </li>
          );
        })}
      </ol>
      <p
        className="rounded-lg border border-border-light bg-surface-secondary px-3 py-2 text-2xs leading-relaxed text-content-secondary"
        data-testid="conversion-note"
      >
        {isUpload
          ? t('conv.note_keep_open', {
              defaultValue: 'Keep this browser tab open until the upload reaches 100%. After that the server works on its own.',
            })
          : t('conv.note_may_leave', {
              defaultValue:
                'Large models can take many minutes. You can leave this page: the server keeps converting and the model appears in your project when it is done.',
            })}
      </p>
    </div>
  );
}
