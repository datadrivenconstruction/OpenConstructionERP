// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The progress surface for sheet OCR: one quiet line with a determinate bar. It appears only while there
 * is something to say, announces state changes politely, and never moves the content it sits above.
 */

import { memo } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertCircle, CheckCircle2, Loader2, X } from 'lucide-react';
import { fmtFixed } from '@/shared/lib/formatters';
import type { SheetOcrState } from './useSheetOcr';

const MB = 1024 * 1024;

export interface OcrStatusChipProps {
  state: SheetOcrState;
  onCancel: () => void;
  onRetry: () => void;
  onDismiss: () => void;
  className?: string;
}

function OcrStatusChipImpl({ state, onCancel, onRetry, onDismiss, className = '' }: OcrStatusChipProps) {
  const { t } = useTranslation();
  if (state.status === 'idle') return null;

  const busy = state.status === 'models' || state.status === 'reading';
  const pct = Math.round(Math.min(1, Math.max(0, state.fraction)) * 100);

  let label: string;
  let detail: string | null = null;
  if (state.status === 'models') {
    label = t('takeoff.ocr.preparing', { defaultValue: 'Preparing the text reader' });
    if (state.totalBytes > 0) {
      detail = t('takeoff.ocr.preparing_progress', {
        defaultValue: '{{loaded}} of {{total}} MB',
        loaded: fmtFixed(state.loadedBytes / MB, 1),
        total: fmtFixed(state.totalBytes / MB, 1),
      });
    }
  } else if (state.status === 'reading') {
    label = t('takeoff.ocr.reading', { defaultValue: 'Reading text' });
    const parts: string[] = [];
    if (state.total > 1 && state.page) parts.push(t('takeoff.ocr.reading_page', { defaultValue: 'Page {{page}}', page: state.page }));
    parts.push(`${pct}%`);
    if (state.lines > 0) parts.push(t('takeoff.ocr.lines_found', { defaultValue: 'Text lines found: {{n}}', n: state.lines }));
    detail = parts.join(' · ');
  } else if (state.status === 'done') {
    label = state.lines > 0
      ? state.engine === 'server'
        ? t('takeoff.ocr.done_server', { defaultValue: 'Read on the server. Text is searchable' })
        : t('takeoff.ocr.done', { defaultValue: 'Text is searchable' })
      : t('takeoff.ocr.none_found', { defaultValue: 'No text found on this page' });
    detail = state.lines > 0 ? t('takeoff.ocr.lines_found', { defaultValue: 'Text lines found: {{n}}', n: state.lines }) : null;
  } else {
    label = t('takeoff.ocr.error', { defaultValue: 'Text could not be read' });
    detail = state.error;
  }

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="takeoff-ocr-status"
      data-state={state.status}
      className={`relative flex min-h-9 items-center gap-2.5 overflow-hidden rounded-lg border border-border-light bg-surface-secondary px-3 py-1.5 text-xs text-content-secondary ${className}`}
    >
      <span className="flex h-4 w-4 shrink-0 items-center justify-center" aria-hidden="true">
        {busy ? (
          <Loader2 size={14} className="animate-spin text-oe-blue motion-reduce:animate-none" />
        ) : state.status === 'done' ? (
          <CheckCircle2 size={14} className="text-semantic-success" />
        ) : (
          <AlertCircle size={14} className="text-semantic-error" />
        )}
      </span>
      <span className="min-w-0 flex-1 break-words sm:truncate">
        <span className="font-medium text-content-primary">{label}</span>
        {detail && <span className="ms-1.5 tabular-nums text-content-tertiary">{detail}</span>}
      </span>
      {state.status === 'error' && (
        <button
          type="button"
          onClick={onRetry}
          className="shrink-0 rounded-md px-2 py-0.5 font-medium text-oe-blue-text hover:bg-oe-blue/10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-oe-blue"
        >
          {t('takeoff.ocr.retry', { defaultValue: 'Try again' })}
        </button>
      )}
      <button
        type="button"
        onClick={busy ? onCancel : onDismiss}
        aria-label={busy ? t('takeoff.ocr.cancel', { defaultValue: 'Cancel' }) : t('takeoff.ocr.dismiss', { defaultValue: 'Dismiss' })}
        className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-content-tertiary hover:bg-surface-tertiary hover:text-content-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-oe-blue"
      >
        <X size={13} aria-hidden="true" />
      </button>
      {busy && (
        <span
          className="absolute inset-x-0 bottom-0 h-0.5 bg-border-light"
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={pct}
          aria-label={label}
        >
          <span className="block h-full bg-oe-blue transition-[width] duration-200 ease-out motion-reduce:transition-none" style={{ width: `${pct}%` }} />
        </span>
      )}
    </div>
  );
}

export const OcrStatusChip = memo(OcrStatusChipImpl);
