// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Schedule viewer and mapping editor. Every cell is a button that highlights the cell on the sheet; every
 * column header carries the role the reader gave it and lets a person change it. Door and window schedules
 * show how many tags the plan carries for each mark next to the number the schedule states.
 */

import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { AlertTriangle, RotateCcw } from 'lucide-react';
import { Badge, Button } from '@/shared/ui';
import {
  COLUMN_ROLES,
  DIMENSION_ROLES,
  LENGTH_UNITS,
  SCHEDULE_KINDS,
  cellOf,
  humanize,
  rowCites,
  rowMark,
  scheduleLabel,
  tagCites,
  tagFor,
  uncertainColumns,
  withColumnRole,
} from './lib';
import type { OverrideBody } from './api';
import type { Cite, Schedule, ScheduleAnalysis } from './types';

interface Props {
  analysis: ScheduleAnalysis;
  busy: boolean;
  canEdit: boolean;
  focusId: string | null;
  onFocusChange: (id: string) => void;
  onGoToPage: (page: number) => void;
  onCite: (cites: Cite[]) => void;
  onOverride: (body: OverrideBody) => void;
}

const SELECT =
  'h-7 w-full rounded-md border border-border bg-surface-primary px-1.5 text-2xs text-content-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue disabled:opacity-60';

export function SchedulesTab({ analysis, busy, canEdit, focusId, onFocusChange, onGoToPage, onCite, onOverride }: Props) {
  const { t } = useTranslation();
  const list = analysis.schedules;
  const active = list.find((s) => s.id === focusId) ?? list[0];
  const [cell, setCell] = useState<string | null>(null);
  useEffect(() => setCell(null), [active?.id]);

  if (!active) {
    return (
      <p className="p-6 text-center text-xs text-content-tertiary" data-testid="schedules-none">
        {t('takeoff_schedules.no_schedules', { defaultValue: 'No schedule or legend table was found in this set.' })}
      </p>
    );
  }
  const hasOverride = !!analysis.overrides[active.id];

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="shrink-0 space-y-2 border-b border-border-light p-3">
        <label className="block">
          <span className="mb-1 block text-2xs font-medium text-content-tertiary">
            {t('takeoff_schedules.table', { defaultValue: 'Table' })}
          </span>
          <select
            className={SELECT}
            value={active.id}
            onChange={(e) => onFocusChange(e.target.value)}
            data-testid="schedule-picker"
          >
            {list.map((s) => (
              <option key={s.id} value={s.id}>
                {scheduleLabel(s)} · {t('takeoff_schedules.page_short', { defaultValue: 'p. {{page}}', page: s.page })}
              </option>
            ))}
          </select>
        </label>
        <div className="flex items-end gap-2">
          <label className="min-w-0 flex-1">
            <span className="mb-1 block text-2xs font-medium text-content-tertiary">
              {t('takeoff_schedules.kind', { defaultValue: 'Kind' })}
            </span>
            <select
              className={SELECT}
              value={active.kind}
              disabled={!canEdit || busy}
              onChange={(e) => onOverride({ schedule_id: active.id, kind: e.target.value })}
              data-testid="schedule-kind"
            >
              {SCHEDULE_KINDS.map((k) => (
                <option key={k} value={k}>{t(`takeoff_schedules.kind_${k}`, { defaultValue: humanize(k) })}</option>
              ))}
            </select>
          </label>
          <Badge size="sm" variant={active.confidence >= 0.85 ? 'success' : active.confidence >= 0.6 ? 'warning' : 'error'}>
            {Math.round(active.confidence * 100)}%
          </Badge>
          {hasOverride && canEdit && (
            <Button
              variant="ghost"
              size="sm"
              disabled={busy}
              onClick={() => onOverride({ schedule_id: active.id, reset: true })}
              icon={<RotateCcw size={13} />}
            >
              {t('takeoff_schedules.reset', { defaultValue: 'Reset' })}
            </Button>
          )}
        </div>
        <button
          type="button"
          onClick={() => onGoToPage(active.page)}
          className="text-2xs font-medium text-oe-blue-text underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
        >
          {t('takeoff_schedules.show_on_sheet', { defaultValue: 'Show on the sheet' })}
        </button>
      </div>

      <div className="min-h-0 flex-1 overflow-auto" aria-busy={busy}>
        <ScheduleTable
          schedule={active}
          analysis={analysis}
          busy={busy}
          canEdit={canEdit}
          cell={cell}
          onCell={setCell}
          onCite={onCite}
          onOverride={onOverride}
        />
      </div>
    </div>
  );
}

function ScheduleTable({
  schedule, analysis, busy, canEdit, cell, onCell, onCite, onOverride,
}: {
  schedule: Schedule;
  analysis: ScheduleAnalysis;
  busy: boolean;
  canEdit: boolean;
  cell: string | null;
  onCell: (k: string | null) => void;
  onCite: Props['onCite'];
  onOverride: Props['onOverride'];
}) {
  const { t } = useTranslation();
  const override = analysis.overrides[schedule.id];
  const uncertain = useMemo(() => new Set(uncertainColumns(schedule)), [schedule]);
  const opening = schedule.kind === 'door' || schedule.kind === 'window';
  const tagged = opening && schedule.columns.some((c) => c.role === 'mark');
  const qtyCol = schedule.columns.find((c) => c.role === 'qty')?.index;

  if (schedule.rows.length === 0) {
    return (
      <p className="p-6 text-center text-xs text-content-tertiary">
        {t('takeoff_schedules.no_rows', { defaultValue: 'The table has a header but no rows the reader could place.' })}
      </p>
    );
  }
  return (
    <table className="w-max min-w-full border-separate border-spacing-0 text-xs" data-testid="schedule-table">
      <caption className="sr-only">{scheduleLabel(schedule)}</caption>
      <thead>
        <tr>
          {schedule.columns.map((c) => {
            const isDim = c.role !== null && DIMENSION_ROLES.has(c.role);
            return (
              <th
                key={c.index}
                scope="col"
                className="sticky top-0 z-10 min-w-28 border-b border-border bg-surface-secondary p-2 text-start align-top font-normal first:start-0 first:z-20"
              >
                <button
                  type="button"
                  disabled={!c.cite}
                  onClick={() => c.cite && onCite([c.cite])}
                  className="mb-1 flex max-w-40 items-center gap-1 truncate text-start text-2xs font-semibold uppercase tracking-wide text-content-secondary hover:text-oe-blue-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
                  title={c.header}
                >
                  {uncertain.has(c.index) && (
                    <AlertTriangle size={11} className="shrink-0 text-semantic-warning" aria-label={t('takeoff_schedules.uncertain_column', { defaultValue: 'The reader is unsure about this column' })} />
                  )}
                  <span className="truncate">{c.header || `#${c.index + 1}`}</span>
                </button>
                <select
                  className={SELECT}
                  value={c.role ?? ''}
                  disabled={!canEdit || busy}
                  aria-label={t('takeoff_schedules.column_role', { defaultValue: 'Meaning of column {{name}}', name: c.header || c.index + 1 })}
                  onChange={(e) =>
                    onOverride({ schedule_id: schedule.id, columns: withColumnRole(schedule, override?.columns, c.index, e.target.value) })
                  }
                >
                  <option value="">{t('takeoff_schedules.role_none', { defaultValue: 'Not used' })}</option>
                  {COLUMN_ROLES.map((r) => (
                    <option key={r} value={r}>{t(`takeoff_schedules.role_${r}`, { defaultValue: humanize(r) })}</option>
                  ))}
                </select>
                {isDim && (
                  <select
                    className={clsx(SELECT, 'mt-1')}
                    value={override?.units?.[String(c.index)] ?? c.unit ?? ''}
                    disabled={!canEdit || busy}
                    aria-label={t('takeoff_schedules.column_unit', { defaultValue: 'Unit of column {{name}}', name: c.header || c.index + 1 })}
                    onChange={(e) =>
                      e.target.value && onOverride({ schedule_id: schedule.id, units: { ...(override?.units ?? {}), [String(c.index)]: e.target.value } })
                    }
                  >
                    {!c.unit && !override?.units?.[String(c.index)] && <option value="">{t('takeoff_schedules.unit_auto', { defaultValue: 'Unit: auto' })}</option>}
                    {LENGTH_UNITS.map((u) => <option key={u} value={u}>{u}</option>)}
                  </select>
                )}
              </th>
            );
          })}
          {tagged && (
            <th scope="col" className="sticky top-0 z-10 min-w-24 border-b border-border bg-surface-secondary p-2 text-start align-top text-2xs font-semibold uppercase tracking-wide text-content-secondary">
              {t('takeoff_schedules.on_plan', { defaultValue: 'On plan' })}
            </th>
          )}
        </tr>
      </thead>
      <tbody>
        {schedule.rows.map((row) => {
          const mark = tagged ? rowMark(schedule, row) : '';
          const tag = mark ? tagFor(analysis.tags, mark) : undefined;
          const stated = qtyCol === undefined ? null : Number(cellOf(row, qtyCol)?.parsed?.n ?? NaN);
          const mismatch = tag && stated !== null && Number.isFinite(stated) && stated !== tag.counted;
          return (
            <tr key={row.index} className="group">
              {schedule.columns.map((c) => {
                const v = cellOf(row, c.index);
                const key = `${row.index}:${c.index}`;
                const on = cell === key;
                return (
                  <td
                    key={c.index}
                    className={clsx('border-b border-border-light p-0 first:sticky first:start-0 first:bg-surface-primary', on && 'bg-oe-blue-subtle')}
                  >
                    {v ? (
                      <button
                        type="button"
                        aria-pressed={on}
                        onClick={() => { onCell(key); onCite([v.cite]); }}
                        onDoubleClick={() => onCite(rowCites(row))}
                        className={clsx(
                          'block w-full min-w-28 max-w-56 truncate px-2 py-1.5 text-start text-content-primary transition-colors hover:bg-surface-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-oe-blue',
                          v.merged_down && 'italic text-content-secondary',
                          on && 'bg-transparent font-medium',
                        )}
                        title={v.merged_down ? t('takeoff_schedules.merged_cell', { defaultValue: '{{text}} (merged cell)', text: v.text }) : v.text}
                      >
                        {v.text}
                      </button>
                    ) : (
                      <span className="block px-2 py-1.5 text-content-tertiary" aria-hidden="true">-</span>
                    )}
                  </td>
                );
              })}
              {tagged && (
                <td className="border-b border-border-light p-0">
                  {tag ? (
                    <button
                      type="button"
                      onClick={() => { const c = tagCites(tag); if (c[0]) onCite(c); }}
                      className="flex w-full items-center gap-1.5 px-2 py-1.5 text-start hover:bg-surface-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-oe-blue"
                      title={t('takeoff_schedules.show_tags', { defaultValue: 'Show the tags on the plan' })}
                    >
                      <span className="font-semibold tabular-nums text-content-primary">{tag.counted}</span>
                      {tag.uncertain > 0 && (
                        <span className="text-2xs text-semantic-warning">
                          {t('takeoff_schedules.n_uncertain', { defaultValue: '+{{count}} unsure', count: tag.uncertain })}
                        </span>
                      )}
                      {mismatch && <AlertTriangle size={12} className="text-semantic-warning" aria-label={t('takeoff_schedules.qty_mismatch_short', { defaultValue: 'Differs from the schedule' })} />}
                    </button>
                  ) : (
                    <span className="block px-2 py-1.5 text-content-tertiary">0</span>
                  )}
                </td>
              )}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
