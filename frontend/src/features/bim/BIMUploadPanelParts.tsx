// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Pieces shared by the two BIM upload surfaces (the Add Model side panel and
 * the landing dropzone): one row per upload job with a cancel control, and the
 * prompt shown when the picked file was already uploaded to the project.
 */

import { useTranslation } from 'react-i18next';
import { CheckCircle2, Copy, Loader2 } from 'lucide-react';
import { useBIMUploadStore, type BIMUploadJob } from '@/stores/useBIMUploadStore';
import { ConversionStages } from '@/shared/ui/ConversionStages';
import { BIM_STAGES } from '@/shared/lib/conversionStages';
import { importWarningLines } from '@/features/boq/importWarnings';
import { findUploadDuplicates, type BIMUploadDuplicate } from './api';

/** Navigation state that keeps the upload panel open across the page's own
 *  /bim -> /bim/<model> redirect. The app shell remounts a page on every
 *  pathname change, so plain component state would be lost. */
export function uploadPanelNavState(open: boolean): { bimUploadOpen: true } | null {
  return open ? { bimUploadOpen: true } : null;
}

export function isUploadPanelOpenInNavState(state: unknown): boolean {
  return (state as { bimUploadOpen?: unknown } | null)?.bimUploadOpen === true;
}

/** Jobs of one project that the upload surfaces list: running, then done. */
export function projectUploadJobs(jobs: Map<string, BIMUploadJob>, projectId: string | null | undefined): BIMUploadJob[] {
  const out: BIMUploadJob[] = [];
  for (const job of jobs.values()) {
    if (job.projectId !== projectId) continue;
    if (job.status === 'uploading' || job.status === 'converting' || job.status === 'ready') out.push(job);
  }
  return out;
}

export function BIMUploadJobRow({ job, variant = 'panel' }: { job: BIMUploadJob; variant?: 'panel' | 'landing' }) {
  const { t } = useTranslation();
  const cancelUpload = useBIMUploadStore((s) => s.cancelUpload);
  const done = job.status === 'ready';
  const frame = done
    ? 'border-semantic-success/30 bg-semantic-success-bg'
    : variant === 'landing'
      ? 'border-oe-blue/30 bg-white dark:bg-gray-900 shadow-sm'
      : 'border-oe-blue/30 bg-oe-blue/5';
  return (
    <div data-testid="bim-upload-job-row" className={`rounded-xl border ${variant === 'landing' ? 'p-3' : 'p-3'} ${frame}`}>
      <div className="flex items-center gap-2 mb-1.5">
        {done ? (
          <CheckCircle2 size={14} className="text-semantic-success shrink-0" />
        ) : (
          <Loader2 size={14} className="text-oe-blue animate-spin shrink-0" />
        )}
        <span className="flex-1 min-w-0 text-xs font-medium text-content-primary truncate">{job.fileName}</span>
        {!done && (
          <button
            type="button"
            onClick={() => cancelUpload(job.id)}
            className="shrink-0 text-2xs font-medium text-content-tertiary hover:text-semantic-error"
            title={
              job.serverConverting
                ? t('bim_upload.cancel_server_tip', {
                    defaultValue: 'Stop the conversion and remove this model from the project.',
                  })
                : undefined
            }
          >
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </button>
        )}
      </div>
      {done ? (
        <>
          <p className="text-2xs text-semantic-success">
            {t('bim.upload_complete_count', { defaultValue: '{{count}} elements', count: job.elementCount })}
          </p>
          {importWarningLines({ quantity_warnings: job.quantityWarnings }, t).map((line, i) => (
            <p key={i} data-testid="bim-upload-quantity-warning" className="mt-1 text-2xs text-semantic-warning">
              {line}
            </p>
          ))}
        </>
      ) : (
        <ConversionStages
          stages={BIM_STAGES}
          current={job.serverConverting ? (job.stageId ?? 'convert') : 'upload'}
          format={job.fileName.split('.').pop()?.toUpperCase()}
          startedAt={job.serverConverting ? (job.serverStartedAt ?? job.startedAt) : null}
          limitS={job.limitS}
          uploadPercent={job.progress}
          uploadDetail={job}
          variant={variant === 'landing' ? 'full' : 'compact'}
        />
      )}
    </div>
  );
}

/** A start that waits for the user to settle a same-file collision. */
export interface PendingDuplicateUpload {
  fileName: string;
  duplicates: BIMUploadDuplicate[];
  start: (parentModelId: string | null) => void;
}

/** Models in the project uploaded from this same file. A failed lookup never
 *  blocks the upload, it only skips the warning. */
export async function lookUpUploadDuplicates(projectId: string, file: File): Promise<BIMUploadDuplicate[]> {
  try {
    return await findUploadDuplicates(projectId, file.name, file.size);
  } catch {
    return [];
  }
}

export function BIMUploadDuplicatePrompt({
  pending,
  onDone,
}: {
  pending: PendingDuplicateUpload;
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const latest = pending.duplicates[0]!;
  return (
    <div
      role="alertdialog"
      aria-live="polite"
      data-testid="bim-upload-duplicate-prompt"
      className="rounded-xl border border-semantic-warning/70 bg-semantic-warning-bg p-3 space-y-2"
    >
      <div className="flex items-start gap-2">
        <Copy size={14} className="text-semantic-warning shrink-0 mt-0.5" />
        <p className="text-xs text-content-primary">
          {t('bim_upload.duplicate_found', {
            defaultValue: '"{{file}}" was already uploaded to this project as "{{model}}".',
            file: pending.fileName,
            model: latest.name,
          })}
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          data-testid="bim-upload-duplicate-version"
          onClick={() => {
            pending.start(latest.model_id);
            onDone();
          }}
          className="px-2.5 py-1 rounded-lg text-2xs font-semibold bg-oe-blue text-white hover:bg-oe-blue-dark"
        >
          {t('bim_upload.duplicate_as_version', {
            defaultValue: 'Upload as new version of "{{model}}"',
            model: latest.name,
          })}
        </button>
        <button
          type="button"
          data-testid="bim-upload-duplicate-separate"
          onClick={() => {
            pending.start(null);
            onDone();
          }}
          className="px-2.5 py-1 rounded-lg text-2xs font-medium border border-border-light text-content-secondary hover:bg-surface-secondary"
        >
          {t('bim_upload.duplicate_as_separate', { defaultValue: 'Upload as a separate model' })}
        </button>
        <button
          type="button"
          onClick={onDone}
          className="px-2.5 py-1 rounded-lg text-2xs font-medium text-content-tertiary hover:text-content-primary"
        >
          {t('common.cancel', { defaultValue: 'Cancel' })}
        </button>
      </div>
    </div>
  );
}
