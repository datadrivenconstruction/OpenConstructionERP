// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * GlobalUploadIndicator — floating widget that shows BIM upload progress.
 *
 * Rendered in AppLayout (always mounted, outside the router outlet) so it
 * survives navigation between pages.  When no uploads exist it renders
 * nothing.  Active/completed uploads appear as a small fixed pill at the
 * bottom-right; clicking expands the full job list.
 *
 * Also installs a `beforeunload` handler when uploads are in flight so
 * the browser warns the user before they accidentally close the tab.
 */

import { useState, useEffect, useCallback, useMemo } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import {
  Upload,
  Check,
  X,
  Loader2,
  ChevronUp,
  ChevronDown,
  AlertTriangle,
  ExternalLink,
  RotateCw,
} from 'lucide-react';
import {
  useBIMUploadStore,
  type BIMUploadJob,
} from '@/stores/useBIMUploadStore';
import { fmtFixed } from '@/shared/lib/formatters';
import { bimQuantityWarningText } from '@/shared/lib/bimQuantityWarning';
import { BIM_STAGES, conversionErrorKind, conversionErrorText, limitMinutes } from '@/shared/lib/conversionStages';
import { ConversionStages } from './ConversionStages';

/* ── Helpers ───────────────────────────────────────────────────────────── */

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${fmtFixed(bytes / 1024, 1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${fmtFixed(bytes / (1024 * 1024), 1)} MB`;
  return `${fmtFixed(bytes / (1024 * 1024 * 1024), 1)} GB`;
}

function timeSince(ts: number, t: (key: string, opts?: Record<string, unknown>) => string): string {
  const sec = Math.round((Date.now() - ts) / 1000);
  if (sec < 60) return t('common.time_just_now', { defaultValue: 'just now' });
  const min = Math.floor(sec / 60);
  if (min < 60) return t('common.time_minutes_ago', { defaultValue: '{{count}}m ago', count: min });
  const hr = Math.floor(min / 60);
  return t('common.time_hours_ago', { defaultValue: '{{count}}h ago', count: hr });
}

/* ── Component ─────────────────────────────────────────────────────────── */

export function GlobalUploadIndicator() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const location = useLocation();
  const jobs = useBIMUploadStore((s) => s.jobs);
  const cancelUpload = useBIMUploadStore((s) => s.cancelUpload);
  const dismissJob = useBIMUploadStore((s) => s.dismissJob);
  const retryJob = useBIMUploadStore((s) => s.retryJob);

  /** Model id the user is currently viewing, if any. Captured from the
   *  two routes that can embed a model id:
   *    /bim/{modelId}
   *    /projects/{projectId}/bim?model={modelId}
   *  When the current URL already shows the just-completed upload there's
   *  nothing new to tell the user — the viewport IS the confirmation —
   *  so we skip the pill entirely. Active ('uploading'/'converting') jobs
   *  still render because the user wants progress feedback. */
  const viewingModelId = useMemo(() => {
    const pathMatch = location.pathname.match(/\/bim\/([0-9a-f-]{36})/i);
    if (pathMatch) return pathMatch[1];
    const searchParams = new URLSearchParams(location.search);
    return searchParams.get('model');
  }, [location.pathname, location.search]);
  // Note: `hasActiveUploads` from the store also returns true while a job is
  // in 'converting' state — but with the async backend that just means the
  // server is processing an already-uploaded file, so leaving the page is
  // safe.  We only want to warn while a file is genuinely being transferred.

  const [expanded, setExpanded] = useState(false);
  /** Tick counter to refresh elapsed-time labels. */
  const [, setTick] = useState(0);

  const allJobs = useMemo(() => Array.from(jobs.values()), [jobs]);
  const active = useMemo(
    () => allJobs.filter((j) => j.status === 'uploading' || j.status === 'converting'),
    [allJobs],
  );
  const finished = useMemo(
    () => allJobs.filter((j) => j.status !== 'uploading' && j.status !== 'converting'),
    [allJobs],
  );

  // Refresh elapsed labels every second while there are active jobs
  useEffect(() => {
    if (active.length === 0) return;
    const iv = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(iv);
  }, [active.length]);

  // Auto-dismiss completed jobs. Lifetime rules:
  //   * 'ready' + user viewing this same model → 0 ms (immediate) —
  //     the 3D viewer already is the confirmation.
  //   * 'ready' otherwise → 8 s; the model list on other pages needs a
  //     brief "done" signal.
  //   * 'error' / 'converter_required' → 5 min; the user needs time to
  //     read what failed and click Retry.
  useEffect(() => {
    if (finished.length === 0) return;
    const timers: ReturnType<typeof setTimeout>[] = [];
    for (const job of finished) {
      if (!job.completedAt) continue;
      const viewingThisModel = job.modelId && job.modelId === viewingModelId;
      const lifetime = job.status === 'ready'
        ? (viewingThisModel ? 0 : 8 * 1000)
        : 5 * 60 * 1000;
      const remaining = lifetime - (Date.now() - job.completedAt);
      if (remaining <= 0) {
        dismissJob(job.id);
      } else {
        timers.push(setTimeout(() => dismissJob(job.id), remaining));
      }
    }
    return () => timers.forEach(clearTimeout);
  }, [finished, dismissJob, viewingModelId]);

  // beforeunload handler: only warn while a file is genuinely being
  // transferred ('uploading' status).  Once the backend has accepted the
  // file ('converting' / 'ready' / etc.) the work continues server-side and
  // closing the tab does not lose anything.  This used to also fire during
  // 'converting', which made the browser nag the user every time they
  // navigated after starting an upload — the warning interrupted the normal
  // "kick off and check back later" workflow.
  useEffect(() => {
    const isTransferring = active.some((j) => j.status === 'uploading');
    if (!isTransferring) return;
    const handler = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, [active]);

  const handleOpen = useCallback(
    (job: BIMUploadJob) => {
      if (job.modelId && job.projectId) {
        navigate(`/projects/${job.projectId}/bim?model=${job.modelId}`);
      }
    },
    [navigate],
  );

  // Don't render anything when there are no jobs
  if (allJobs.length === 0) return null;

  // Pick the "primary" active job for the minimized pill
  const primary = active[0] || finished[0];
  if (!primary) return null;

  // Minimized pill
  if (!expanded) {
    const isActive = primary.status === 'uploading' || primary.status === 'converting';
    return (
      <button
        onClick={() => setExpanded(true)}
        className="oe-dock-aware fixed bottom-20 right-4 z-[60] flex items-center gap-2.5 px-3.5 py-2.5 rounded-xl bg-surface-elevated border border-border-light shadow-lg hover:shadow-xl transition-all max-w-xs"
      >
        {isActive ? (
          <Loader2 size={14} className="text-oe-blue animate-spin shrink-0" />
        ) : primary.status === 'ready' ? (
          <Check size={14} className="text-semantic-success shrink-0" />
        ) : primary.status === 'error' ? (
          <X size={14} className="text-semantic-error shrink-0" />
        ) : (
          <AlertTriangle size={14} className="text-semantic-warning shrink-0" />
        )}
        <div className="flex-1 min-w-0">
          <p className="text-xs font-medium text-content-primary truncate">
            {primary.fileName}
          </p>
          {isActive && (
            <div className="mt-1 text-start">
              <ConversionStages
                variant="compact"
                stages={BIM_STAGES}
                current={primary.serverConverting ? (primary.stageId ?? 'convert') : 'upload'}
                format={primary.fileName.split('.').pop()?.toUpperCase()}
                startedAt={primary.serverConverting ? (primary.serverStartedAt ?? primary.startedAt) : null}
                limitS={primary.limitS}
                uploadPercent={primary.progress}
                uploadDetail={primary}
              />
            </div>
          )}
          {!isActive && primary.status === 'ready' && (
            <p className="text-2xs text-semantic-success mt-0.5">
              {t('bim.upload_indicator_ready', {
                defaultValue: '{{count}} elements',
                count: primary.elementCount,
              })}
            </p>
          )}
        </div>
        {active.length > 1 && (
          <span className="text-2xs text-content-tertiary bg-surface-secondary px-1.5 py-0.5 rounded-full">
            +{active.length - 1}
          </span>
        )}
        <ChevronUp size={12} className="text-content-tertiary shrink-0" />
      </button>
    );
  }

  // Expanded panel
  return (
    <div className="oe-dock-aware fixed bottom-20 right-4 z-[60] w-80 rounded-xl bg-surface-elevated border border-border-light shadow-xl overflow-hidden animate-fade-in">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-2.5 bg-surface-secondary/50 border-b border-border-light">
        <div className="flex items-center gap-2">
          <Upload size={14} className="text-oe-blue" />
          <span className="text-xs font-semibold text-content-primary">
            {t('bim.upload_indicator_title', { defaultValue: 'BIM Uploads' })}
          </span>
        </div>
        <button
          onClick={() => setExpanded(false)}
          className="p-1 rounded hover:bg-surface-secondary text-content-tertiary"
          aria-label={t('common.collapse', { defaultValue: 'Collapse' })}
        >
          <ChevronDown size={14} />
        </button>
      </div>

      {/* Job list */}
      <div className="max-h-64 overflow-y-auto divide-y divide-border-light">
        {allJobs.map((job) => (
          <JobRow
            key={job.id}
            job={job}
            onCancel={() => cancelUpload(job.id)}
            onDismiss={() => dismissJob(job.id)}
            onRetry={() => retryJob(job.id)}
            onOpen={() => handleOpen(job)}
          />
        ))}
      </div>
    </div>
  );
}

/* ── Job Row ───────────────────────────────────────────────────────────── */

function JobRow({
  job,
  onCancel,
  onDismiss,
  onRetry,
  onOpen,
}: {
  job: BIMUploadJob;
  onCancel: () => void;
  onDismiss: () => void;
  onRetry: () => void;
  onOpen: () => void;
}) {
  const { t } = useTranslation();
  const isActive = job.status === 'uploading' || job.status === 'converting';
  const isDone = job.status === 'ready';
  const isError = job.status === 'error';
  const errText = conversionErrorText(t, conversionErrorKind(job.errorCode), {
    format: job.fileName.split('.').pop()?.toUpperCase(),
    minutes: job.errorCode === 'ui_stalled' ? 45 : limitMinutes(job.limitS),
  });
  const isConverterRequired = job.status === 'converter_required';

  return (
    <div className="px-4 py-3 flex items-start gap-3">
      {/* Status icon */}
      <div className="mt-0.5 shrink-0">
        {isActive && <Loader2 size={16} className="text-oe-blue animate-spin" />}
        {isDone && <Check size={16} className="text-semantic-success" />}
        {isError && <X size={16} className="text-semantic-error" />}
        {isConverterRequired && <AlertTriangle size={16} className="text-semantic-warning" />}
      </div>

      {/* Content */}
      <div className="flex-1 min-w-0">
        <p className="text-xs font-medium text-content-primary truncate">
          {job.fileName}
        </p>
        <p className="text-2xs text-content-quaternary">
          {formatFileSize(job.fileSize)}
        </p>

        {/* Active: named stage, real upload percent, then elapsed time against the limit */}
        {isActive && (
          <div className="mt-1.5">
            <ConversionStages
              variant="compact"
              stages={BIM_STAGES}
              current={job.serverConverting ? (job.stageId ?? 'convert') : 'upload'}
              format={job.fileName.split('.').pop()?.toUpperCase()}
              startedAt={job.serverConverting ? (job.serverStartedAt ?? job.startedAt) : null}
              limitS={job.limitS}
              uploadPercent={job.progress}
              uploadDetail={job}
            />
            {job.serverConverting && (
              <p className="text-2xs text-content-quaternary mt-0.5">
                {t('conv.dock_may_leave', {
                  defaultValue: 'The file is uploaded. You can keep working: the server continues on its own.',
                })}
              </p>
            )}
          </div>
        )}

        {/* Completed: element count + open button */}
        {isDone && (
          <div className="mt-1 flex items-center gap-2">
            <span className="text-2xs text-semantic-success">
              {t('bim.upload_indicator_ready', {
                defaultValue: '{{count}} elements',
                count: job.elementCount,
              })}
            </span>
            {job.completedAt && (
              <span className="text-2xs text-content-quaternary">
                {timeSince(job.completedAt, t)}
              </span>
            )}
          </div>
        )}

        {/* Imported, but without quantities (converter missing) */}
        {isDone && job.quantitiesWarning && (
          <p
            role="status"
            data-testid="upload-quantities-warning"
            className="text-2xs text-semantic-warning mt-0.5 flex items-start gap-1"
          >
            <AlertTriangle size={11} className="shrink-0 mt-px" />
            <span>
              {t(bimQuantityWarningText(job.quantitiesWarning).key, {
                defaultValue: bimQuantityWarningText(job.quantitiesWarning).defaultValue,
              })}
            </span>
          </p>
        )}

        {/* Error */}
        {isError && (
          <div className="mt-0.5" role="alert">
            {job.errorCode ? (
              <>
                <p className="text-2xs font-medium text-semantic-error">{errText.title}</p>
                <p className="text-2xs text-content-tertiary">{errText.body}</p>
              </>
            ) : (
              <p className="text-2xs text-semantic-error line-clamp-2">
                {job.errorMessage || t('bim.upload_indicator_error', { defaultValue: 'Upload failed' })}
              </p>
            )}
          </div>
        )}

        {/* Converter required */}
        {isConverterRequired && (
          <p className="text-2xs text-semantic-warning mt-0.5 line-clamp-2">
            {job.errorMessage ||
              t('bim.upload_indicator_converter', {
                defaultValue: 'Converter not installed',
              })}
          </p>
        )}

        {/* Action buttons */}
        <div className="mt-1.5 flex items-center gap-2">
          {isActive && (
            <button
              onClick={onCancel}
              className="text-2xs text-content-tertiary hover:text-semantic-error font-medium"
            >
              {t('common.cancel', { defaultValue: 'Cancel' })}
            </button>
          )}
          {isDone && job.modelId && (
            <button
              onClick={onOpen}
              className="inline-flex items-center gap-1 text-2xs text-oe-blue hover:underline font-medium"
            >
              <ExternalLink size={10} />
              {t('bim.upload_indicator_open', { defaultValue: 'Open' })}
            </button>
          )}
          {(isError || isConverterRequired) && (
            <button
              onClick={onRetry}
              className="inline-flex items-center gap-1 text-2xs text-oe-blue hover:underline font-medium"
            >
              <RotateCw size={10} />
              {t('bim.upload_indicator_retry', { defaultValue: 'Retry' })}
            </button>
          )}
          {/* Dismiss is always available — for finished jobs it's the
              normal "clear from queue" action; for jobs still in flight
              it lets the user hide a stuck dock entry without aborting
              the server-side conversion (Cancel does that). Without
              this, a job that hangs in 'converting' (e.g. backend
              processing without a status update) traps the dock on
              screen with no way to dismiss it short of full reload. */}
          <button
            onClick={onDismiss}
            className="text-2xs text-content-quaternary hover:text-content-secondary ms-auto"
            title={
              isActive
                ? t('bim.upload_indicator_dismiss_active_tip', {
                    defaultValue:
                      'Hide this entry from the dock. The conversion continues on the server.',
                  })
                : undefined
            }
          >
            {t('common.dismiss', { defaultValue: 'Dismiss' })}
          </button>
        </div>
      </div>
    </div>
  );
}
