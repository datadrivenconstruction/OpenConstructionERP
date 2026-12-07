import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { AlertTriangle, ArrowRightLeft, Check, CircleDashed, PencilRuler, Trash2 } from 'lucide-react';
import { Badge, EmptyState } from '@/shared/ui';
import type { AnalyzeResponse, ChangeStatus, MeasurementChange } from './api';
import { groupChanges, needsAttention, regionOf, STATUS_TONE } from './lib/model';

const ICON: Record<ChangeStatus, typeof Check> = { unchanged: Check, affected: PencilRuler, moved: ArrowRightLeft, removed: Trash2 };

interface Props {
  analysis: AnalyzeResponse;
  selectedId: string | null;
  onSelect: (c: MeasurementChange, region: number[] | null) => void;
  onCarry: () => void;
  carrying: boolean;
}

/** Measurements grouped by what the diff found, with the suggested action and a one-click carry-over with checks. */
export function ChangesPanel({ analysis, selectedId, onSelect, onCarry, carrying }: Props) {
  const { t } = useTranslation();
  const [hideUnchanged, setHideUnchanged] = useState(true);
  const groups = useMemo(() => groupChanges(analysis.changes, hideUnchanged), [analysis.changes, hideUnchanged]);
  const s = analysis.summary;
  const label: Record<ChangeStatus, string> = {
    removed: t('takeoff_revisions.status_removed', { defaultValue: 'Removed' }),
    moved: t('takeoff_revisions.status_moved', { defaultValue: 'Moved' }),
    affected: t('takeoff_revisions.status_affected', { defaultValue: 'Affected' }),
    unchanged: t('takeoff_revisions.status_unchanged', { defaultValue: 'Unchanged' }),
  };
  const action = (c: MeasurementChange) =>
    ({
      keep: t('takeoff_revisions.action_keep', { defaultValue: 'Keep as measured' }),
      move: t('takeoff_revisions.action_move', { defaultValue: 'Move with the linework' }),
      remeasure: t('takeoff_revisions.action_remeasure', { defaultValue: 'Measure again' }),
      remove: t('takeoff_revisions.action_remove', { defaultValue: 'Drop from this revision' }),
    })[c.action];
  const reason = (c: MeasurementChange) =>
    t(`takeoff_revisions.reason_${c.reason}`, {
      defaultValue:
        {
          linework_intact: 'The lines it follows are unchanged.',
          linework_changed: 'Part of the lines it follows changed.',
          linework_added: 'New linework runs along its edge.',
          interior_changed: 'Linework inside it changed.',
          linework_gone: 'The lines it follows are gone.',
          linework_moved: 'The lines it follows moved as a whole.',
          linework_moved_ambiguous: 'It may have moved, but more than one landing fits.',
          unverifiable: 'It does not follow vector lines, so the drawing cannot confirm it.',
          sheet_missing: 'The sheet is not in the new revision.',
          no_geometry: 'It has no geometry to check.',
        }[c.reason] ?? c.reason,
    });
  const attention = analysis.changes.filter(needsAttention).length;

  if (!analysis.changes.length)
    return (
      <EmptyState
        icon={<CircleDashed size={20} />}
        title={t('takeoff_revisions.no_measurements_title', { defaultValue: 'No measurements on the earlier revision' })}
        description={t('takeoff_revisions.no_measurements_desc', { defaultValue: 'Measure the earlier revision, or open the ledger to see only quantities.' })}
      />
    );

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="grid grid-cols-4 gap-2 p-4 pb-3" role="group" aria-label={t('takeoff_revisions.summary_aria', { defaultValue: 'Summary of measurement changes' })}>
        {(['removed', 'moved', 'affected', 'unchanged'] as ChangeStatus[]).map((k) => (
          <div key={k} className="rounded-lg border border-border-light bg-surface-elevated px-2.5 py-2">
            <p className={clsx('text-lg font-semibold tabular-nums leading-none', STATUS_TONE[k].text)}>{s[k] ?? 0}</p>
            <p className="mt-1 truncate text-2xs text-content-tertiary">{label[k]}</p>
          </div>
        ))}
      </div>
      {!analysis.vector_available && (
        <p className="mx-4 mb-3 flex items-start gap-2 rounded-md bg-semantic-warning-bg px-3 py-2 text-xs text-content-secondary" role="note">
          <AlertTriangle size={14} className="mt-0.5 shrink-0 text-semantic-warning" aria-hidden="true" />
          {t('takeoff_revisions.no_vector_all', { defaultValue: 'These sheets carry no vector linework, so no measurement could be checked against the drawing.' })}
        </p>
      )}
      <div className="flex items-center justify-between px-4 pb-2">
        <label className="flex items-center gap-2 text-xs text-content-secondary">
          <input type="checkbox" checked={hideUnchanged} onChange={(e) => setHideUnchanged(e.target.checked)} className="h-3.5 w-3.5 rounded accent-oe-blue" />
          {t('takeoff_revisions.hide_unchanged', { defaultValue: 'Hide unchanged' })}
        </label>
        {s.unverifiable > 0 && (
          <Badge variant="neutral">{t('takeoff_revisions.unverifiable_n', { defaultValue: '{{n}} cannot be verified', n: s.unverifiable })}</Badge>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        {groups.length === 0 && (
          <p className="px-2 py-6 text-center text-xs text-content-tertiary">{t('takeoff_revisions.all_unchanged', { defaultValue: 'Every measurement sits on unchanged linework.' })}</p>
        )}
        {groups.map((g) => {
          const Icon = ICON[g.status];
          return (
            <section key={g.status} className="mb-3" aria-label={label[g.status]}>
              <h3 className="sticky top-0 z-10 flex items-center gap-1.5 bg-surface-primary px-2 py-1.5 text-2xs font-semibold uppercase tracking-wide text-content-tertiary">
                <Icon size={12} aria-hidden="true" className={STATUS_TONE[g.status].text} />
                {label[g.status]} <span className="tabular-nums">{g.items.length}</span>
              </h3>
              <ul>
                {g.items.map((c) => (
                  <li key={c.measurement_id}>
                    <button
                      type="button"
                      onClick={() => onSelect(c, regionOf(c))}
                      aria-pressed={c.measurement_id === selectedId}
                      className={clsx(
                        'flex w-full items-start gap-2.5 rounded-lg px-2.5 py-2 text-start outline-none transition-colors hover:bg-surface-secondary focus-visible:ring-2 focus-visible:ring-oe-blue',
                        c.measurement_id === selectedId && 'bg-oe-blue/10',
                      )}
                    >
                      <span aria-hidden="true" className={clsx('mt-1.5 h-2 w-2 shrink-0 rounded-full', STATUS_TONE[c.status].dot)} />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-xs font-medium text-content-primary">{c.label || c.group_name || c.measurement_id.slice(0, 8)}</span>
                        <span className="block text-2xs text-content-tertiary">
                          {t('takeoff_revisions.sheet_n', { defaultValue: 'Sheet {{n}}', n: c.page_old })}
                          {c.group_name ? ` · ${c.group_name}` : ''}
                        </span>
                        <span className="mt-0.5 block text-2xs text-content-secondary">{reason(c)}</span>
                        {c.status !== 'unchanged' && <span className="mt-0.5 block text-2xs font-medium text-oe-blue">{action(c)}</span>}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          );
        })}
      </div>
      <footer className="shrink-0 border-t border-border-light p-3">
        <button
          type="button"
          onClick={onCarry}
          disabled={carrying}
          className="oe-btn-primary w-full justify-center disabled:opacity-60"
        >
          {t('takeoff_revisions.carry_checked', { defaultValue: 'Carry over with checks' })}
        </button>
        <p className="mt-2 text-center text-2xs text-content-tertiary">
          {t('takeoff_revisions.carry_hint', {
            defaultValue: 'Copies land as review items. {{n}} need a look; removed ones are not copied.',
            n: attention,
          })}
        </p>
      </footer>
    </div>
  );
}
