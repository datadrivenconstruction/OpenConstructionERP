import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, Loader2 } from 'lucide-react';
import { formatDuration } from '@/shared/lib/duration';
import { formatBytes } from '@/shared/ui/UploadProgress';
import { downloadPercent, type EntityLoadProgress } from '../lib/entity-load-progress';

/** Stage list shown while a converted drawing is fetched and read in the browser. */
export function ViewerLoadProgress({ progress }: { progress: EntityLoadProgress | null }) {
  const { t } = useTranslation();
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const started = Date.now();
    const iv = setInterval(() => setElapsed(Math.round((Date.now() - started) / 1000)), 1000);
    return () => clearInterval(iv);
  }, []);

  const phase = progress?.phase ?? 'download';
  const percent = progress ? downloadPercent(progress) : null;
  const steps: { id: 'download' | 'parse'; label: string }[] = [
    { id: 'download', label: t('dwg_takeoff.load_stage_download', { defaultValue: 'Downloading the drawing' }) },
    { id: 'parse', label: t('dwg_takeoff.load_stage_parse', { defaultValue: 'Preparing shapes and layers' }) },
  ];

  return (
    <div className="w-full space-y-2" data-testid="dwg-viewer-load-progress" role="status" aria-live="polite">
      <div
        className="h-1.5 w-full rounded-full bg-surface-tertiary overflow-hidden"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent ?? undefined}
        aria-label={t('dwg_takeoff.load_progress_label', { defaultValue: 'Loading the drawing' })}
      >
        <div
          className={percent === null ? 'h-full w-1/3 rounded-full bg-oe-blue/70 animate-pulse' : 'h-full rounded-full bg-oe-blue transition-all duration-300'}
          style={percent === null ? undefined : { width: `${phase === 'parse' ? 100 : percent}%` }}
        />
      </div>
      <ol className="space-y-1">
        {steps.map((s) => {
          const state = s.id === phase ? 'current' : phase === 'parse' ? 'done' : 'pending';
          return (
            <li key={s.id} data-state={state} className="flex items-center gap-2 text-2xs text-content-secondary">
              {state === 'done' ? (
                <Check size={12} className="text-semantic-success" aria-hidden="true" />
              ) : state === 'current' ? (
                <Loader2 size={12} className="animate-spin text-oe-blue" aria-hidden="true" />
              ) : (
                <span className="w-3" />
              )}
              <span className={state === 'pending' ? 'text-content-quaternary' : undefined}>{s.label}</span>
              {state === 'current' && s.id === 'download' && progress && progress.loaded > 0 && (
                <span className="tabular-nums text-content-tertiary" data-testid="dwg-load-bytes">
                  {progress.total > 0
                    ? t('upload_progress.of_size', {
                        defaultValue: '{{loaded}} of {{total}}',
                        loaded: formatBytes(progress.loaded),
                        total: formatBytes(progress.total),
                      })
                    : formatBytes(progress.loaded)}
                </span>
              )}
            </li>
          );
        })}
      </ol>
      <p className="text-2xs text-content-quaternary tabular-nums">
        {t('dwg_takeoff.load_elapsed', { defaultValue: 'Loading for {{elapsed}}', elapsed: formatDuration(t, elapsed, 's', { parts: 2, empty: '0s' }) })}
      </p>
    </div>
  );
}
