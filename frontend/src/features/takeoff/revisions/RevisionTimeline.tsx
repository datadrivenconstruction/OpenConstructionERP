import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import clsx from 'clsx';
import { Copy, Layers } from 'lucide-react';
import { EmptyState, ErrorState, Skeleton } from '@/shared/ui';
import { revisionsApi, type TimelineSeries, type TimelineVersion } from './api';

interface Props {
  projectId: string;
  fromId: string;
  toId: string;
  onPick: (fromId: string, toId: string) => void;
}

const when = (iso: string | null, locale: string): string => {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString(locale, { day: 'numeric', month: 'short', year: 'numeric' });
};

function Version({ v, side, locale, onPick }: { v: TimelineVersion; side: 'from' | 'to' | null; locale: string; onPick: () => void }) {
  const { t } = useTranslation();
  const dup = v.duplicate_of != null;
  return (
    <li className="relative ps-7">
      <span aria-hidden="true" className={clsx('absolute start-[7px] top-3 h-2.5 w-2.5 rounded-full border-2 border-surface-primary', side === 'to' ? 'bg-semantic-success ring-2 ring-semantic-success/30' : side === 'from' ? 'bg-semantic-error ring-2 ring-semantic-error/30' : dup ? 'bg-border' : 'bg-content-tertiary')} />
      <button
        type="button"
        onClick={onPick}
        aria-current={side ? 'true' : undefined}
        className={clsx('w-full rounded-lg px-2.5 py-2 text-start outline-none transition-colors hover:bg-surface-secondary focus-visible:ring-2 focus-visible:ring-oe-blue', side && 'bg-surface-secondary')}
      >
        <span className="flex items-center gap-1.5">
          <span className="text-xs font-semibold tabular-nums text-content-primary">
            {dup ? t('takeoff_revisions.duplicate', { defaultValue: 'Copy' }) : `v${v.version}`}
          </span>
          {v.revision && <span className="rounded bg-surface-tertiary px-1.5 text-2xs font-medium text-content-secondary">{v.revision}</span>}
          {side && (
            <span className={clsx('ms-auto text-2xs font-medium', side === 'to' ? 'text-semantic-success' : 'text-semantic-error')}>
              {side === 'to' ? t('takeoff_revisions.after', { defaultValue: 'After' }) : t('takeoff_revisions.before', { defaultValue: 'Before' })}
            </span>
          )}
        </span>
        <span className="block truncate text-2xs text-content-tertiary">{v.filename}</span>
        <span className="mt-0.5 flex items-center gap-1.5 text-2xs text-content-tertiary">
          {when(v.created_at, locale)}
          {v.pages != null && <span>· {t('takeoff_revisions.pages_n', { defaultValue: '{{n}} sheets', n: v.pages })}</span>}
          {dup && (
            <span className="inline-flex items-center gap-0.5 text-semantic-warning" title={t('takeoff_revisions.duplicate_hint', { defaultValue: 'Byte-identical to an earlier upload' })}>
              <Copy size={10} aria-hidden="true" />
              {t('takeoff_revisions.identical', { defaultValue: 'identical file' })}
            </span>
          )}
        </span>
      </button>
    </li>
  );
}

function Series({ s, fromId, toId, locale, onPick }: { s: TimelineSeries; fromId: string; toId: string; locale: string; onPick: Props['onPick'] }) {
  return (
    <section className="mb-4" aria-label={s.title}>
      <h3 className="mb-1 flex items-center gap-1.5 truncate px-2 text-xs font-semibold text-content-primary">
        <Layers size={12} aria-hidden="true" className="text-content-tertiary" />
        <span className="truncate">{s.title}</span>
      </h3>
      <ol className="relative">
        <span aria-hidden="true" className="absolute start-3 top-3 bottom-3 w-px bg-border-light" />
        {s.versions.map((v) => (
          <Version
            key={v.id}
            v={v}
            locale={locale}
            side={v.id === toId ? 'to' : v.id === fromId ? 'from' : null}
            onPick={() => {
              // A version is compared with the one before it; the first version with the one after it.
              const target = v.duplicate_of ?? v.id;
              const next = s.versions.find((x) => x.previous_id === target)?.id;
              if (v.previous_id) onPick(v.previous_id, target);
              else if (next) onPick(target, next);
            }}
          />
        ))}
      </ol>
    </section>
  );
}

/** Drawing series with numbered versions; picking a version compares it with the one before. */
export function RevisionTimeline({ projectId, fromId, toId, onPick }: Props) {
  const { t, i18n } = useTranslation();
  const q = useQuery({ queryKey: ['takeoff-revisions', 'timeline', projectId], queryFn: () => revisionsApi.timeline(projectId), staleTime: 60_000 });
  if (q.isLoading)
    return (
      <div className="space-y-2 p-3" role="status" aria-busy="true">
        {[0, 1, 2, 3].map((i) => (
          <Skeleton key={i} className="h-12 w-full" />
        ))}
      </div>
    );
  if (q.isError || !q.data) return <ErrorState compact title={t('takeoff_revisions.timeline_error', { defaultValue: 'The timeline could not be loaded' })} onRetry={() => void q.refetch()} />;
  const multi = q.data.series.filter((s) => s.versions.length > 1);
  const rest = q.data.series.filter((s) => s.versions.length <= 1);
  if (!q.data.series.length)
    return <EmptyState title={t('takeoff_revisions.timeline_empty', { defaultValue: 'No drawings yet' })} description={t('takeoff_revisions.timeline_empty_desc', { defaultValue: 'Upload a drawing and its later issues land here as numbered versions.' })} />;
  return (
    <nav aria-label={t('takeoff_revisions.timeline', { defaultValue: 'Revision timeline' })} className="p-2">
      {multi.map((s) => (
        <Series key={s.key} s={s} fromId={fromId} toId={toId} locale={i18n.language} onPick={onPick} />
      ))}
      {multi.length === 0 && (
        <p className="px-2 py-4 text-xs text-content-tertiary">
          {t('takeoff_revisions.single_versions', { defaultValue: 'Every drawing has a single issue so far. Upload the next revision and it joins the same series automatically.' })}
        </p>
      )}
      {rest.length > 0 && multi.length > 0 && (
        <p className="px-2 text-2xs text-content-tertiary">{t('takeoff_revisions.single_n', { defaultValue: 'Drawings with a single issue: {{n}}', n: rest.length })}</p>
      )}
    </nav>
  );
}
