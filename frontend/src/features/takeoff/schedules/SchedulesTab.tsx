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
import { fmtList } from '@/shared/lib/formatters';
import { SearchableSelect } from '@/shared/ui/SearchableSelect';
import {
  COLUMN_ROLES,
  DIMENSION_ROLES,
  LENGTH_UNITS,
  SCHEDULE_KINDS,
  cellOf,
  humanize,
  rowMark,
  scheduleLabel,
  tagCites,
  tagFor,
  uncertainColumns,
  withColumnRole,
} from './lib';
import type { OverrideBody } from './api';
import type { Cite, ColumnInfo, Schedule, ScheduleAnalysis } from './types';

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

export function SchedulesTab({ analysis, busy, canEdit, focusId, onFocusChange, onGoToPage, onCite, onOverride }: Props) {
  const { t } = useTranslation();
  const list = analysis.schedules;
  const active = list.find((s) => s.id === focusId) ?? list[0];
  const [cell, setCell] = useState<string | null>(null);
  const [col, setCol] = useState<number | null>(null);
  useEffect(() => { setCell(null); setCol(null); }, [active?.id]);

  const tableOptions = useMemo(
    () => list.map((s) => ({
      value: s.id,
      label: scheduleLabel(s),
      meta: t('takeoff_schedules.page_short', { defaultValue: 'p. {{page}}', page: s.page }),
    })),
    [list, t],
  );
  const kindOptions = useMemo(
    () => SCHEDULE_KINDS.map((k) => ({ value: k, label: t(`takeoff_schedules.kind_${k}`, { defaultValue: humanize(k) }) })),
    [t],
  );

  const unread = analysis.unread_pages ?? [];
  const notes: string[] = [];
  if (unread.length > 0) {
    notes.push(
      t('takeoff_schedules.pages_unread', {
        defaultValue:
          'Tables were not read on these sheets, they are too heavy: {{pages}}. Export the schedule from your CAD program on a sheet of its own and upload that file.',
        pages: fmtList(unread.map((u) => String(u.page))),
      }),
    );
  }
  if (analysis.stats.tag_pages_skipped > 0) {
    notes.push(
      t('takeoff_schedules.tags_not_counted', {
        defaultValue: 'Tags were not counted on the plans: this set holds too much text.',
      }),
    );
  }
  const unreadNote = notes.length > 0 && (
    <div role="status" className="flex gap-2 p-3 text-xs text-semantic-warning" data-testid="schedules-unread">
      <AlertTriangle size={14} className="shrink-0" aria-hidden="true" />
      <div className="space-y-1">
        {notes.map((note) => (
          <p key={note}>{note}</p>
        ))}
      </div>
    </div>
  );

  if (!active) {
    if (unread.length > 0) return unreadNote;
    return (
      <p className="p-6 text-center text-xs text-content-tertiary" data-testid="schedules-none">
        {t('takeoff_schedules.no_schedules', { defaultValue: 'No schedule or legend table was found in this set.' })}
      </p>
    );
  }
  const hasOverride = !!analysis.overrides[active.id];
  const column = active.columns.find((c) => c.index === col) ?? null;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {unreadNote}
      <div className="shrink-0 space-y-2 border-b border-border-light p-3">
        <div className="flex items-center gap-2">
          <div className="min-w-0 flex-1">
            <SearchableSelect
              value={active.id}
              onChange={onFocusChange}
              options={tableOptions}
              searchThreshold={8}
              data-testid="schedule-picker"
              id="schedule-picker"
            />
          </div>
          <Badge size="sm" variant={active.confidence >= 0.85 ? 'success' : active.confidence >= 0.6 ? 'warning' : 'error'}>
            {Math.round(active.confidence * 100)}%
          </Badge>
        </div>
        <div className="flex items-center gap-2">
          <span className="shrink-0 text-2xs font-medium text-content-tertiary">{t('takeoff_schedules.kind', { defaultValue: 'Kind' })}</span>
          <div className="w-32">
            <SearchableSelect
              value={active.kind}
              onChange={(k) => onOverride({ schedule_id: active.id, kind: k })}
              options={kindOptions}
              disabled={!canEdit || busy}
              searchThreshold={20}
              data-testid="schedule-kind"
            />
          </div>
          <button
            type="button"
            onClick={() => onGoToPage(active.page)}
            className="ms-auto text-2xs font-medium text-oe-blue-text underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
          >
            {t('takeoff_schedules.show_on_sheet', { defaultValue: 'Show on the sheet' })}
          </button>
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
        {column ? (
          <ColumnEditor
            schedule={active}
            column={column}
            override={analysis.overrides[active.id]}
            busy={busy}
            canEdit={canEdit}
            onOverride={onOverride}
          />
        ) : (
          <p className="text-2xs text-content-tertiary">
            {t('takeoff_schedules.pick_column', { defaultValue: 'Select a column header to check or change what it means.' })}
          </p>
        )}
      </div>

      <div className="min-h-0 flex-1 overflow-auto" aria-busy={busy}>
        <ScheduleTable
          schedule={active}
          analysis={analysis}
          cell={cell}
          col={col}
          onCol={setCol}
          onCell={setCell}
          onCite={onCite}
        />
      </div>
    </div>
  );
}

function ColumnEditor({
  schedule, column, override, busy, canEdit, onOverride,
}: {
  schedule: Schedule;
  column: ColumnInfo;
  override: ScheduleAnalysis['overrides'][string] | undefined;
  busy: boolean;
  canEdit: boolean;
  onOverride: Props['onOverride'];
}) {
  const { t } = useTranslation();
  const roleLabel = (r: string) => t(`takeoff_schedules.role_${r}`, { defaultValue: humanize(r) });
  const options = useMemo(
    () => COLUMN_ROLES.map((r) => ({ value: r, label: roleLabel(r) })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [t],
  );
  const unitOptions = LENGTH_UNITS.map((u) => ({ value: u, label: u }));
  const setRole = (role: string) =>
    onOverride({ schedule_id: schedule.id, columns: withColumnRole(schedule, override?.columns, column.index, role) });
  const dim = column.role !== null && DIMENSION_ROLES.has(column.role);
  const unit = override?.units?.[String(column.index)] ?? column.unit ?? '';
  return (
    <div className="space-y-1.5 rounded-lg border border-border-light bg-surface-secondary p-2" data-testid="column-editor">
      <div className="flex items-center gap-2">
        <span className="min-w-0 flex-1 truncate text-xs font-semibold text-content-primary" title={column.header}>
          {column.header || `#${column.index + 1}`}
        </span>
        <label className="sr-only" htmlFor="column-role">
          {t('takeoff_schedules.column_role', { defaultValue: 'Meaning of column {{name}}', name: column.header || column.index + 1 })}
        </label>
        <div className="w-36">
          <SearchableSelect
            id="column-role"
            value={column.role ?? ''}
            onChange={setRole}
            options={options}
            allowEmpty
            emptyLabel={t('takeoff_schedules.role_none', { defaultValue: 'Not used' })}
            placeholder={t('takeoff_schedules.role_none', { defaultValue: 'Not used' })}
            disabled={!canEdit || busy}
            data-testid="column-role"
          />
        </div>
        {dim && (
          <div className="w-20">
            <SearchableSelect
              value={unit}
              onChange={(u) => onOverride({ schedule_id: schedule.id, units: { ...(override?.units ?? {}), [String(column.index)]: u } })}
              options={unitOptions}
              placeholder={t('takeoff_schedules.unit_auto', { defaultValue: 'Auto' })}
              disabled={!canEdit || busy}
              searchThreshold={20}
              data-testid="column-unit"
            />
          </div>
        )}
      </div>
      {column.alternatives.length > 0 && canEdit && (
        <div className="flex flex-wrap items-center gap-1">
          <span className="text-2xs text-content-tertiary">{t('takeoff_schedules.could_be', { defaultValue: 'Could also be' })}</span>
          {column.alternatives.slice(0, 3).map((a) => (
            <button
              key={a.role}
              type="button"
              disabled={busy}
              onClick={() => setRole(a.role)}
              className="h-5 rounded-full bg-surface-primary px-2 text-2xs text-content-secondary ring-1 ring-border-light transition-colors hover:text-oe-blue-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue disabled:opacity-60"
            >
              {roleLabel(a.role)}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function ScheduleTable({
  schedule, analysis, cell, col, onCol, onCell, onCite,
}: {
  schedule: Schedule;
  analysis: ScheduleAnalysis;
  cell: string | null;
  col: number | null;
  onCol: (c: number) => void;
  onCell: (k: string | null) => void;
  onCite: Props['onCite'];
}) {
  const { t } = useTranslation();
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
            const isOn = col === c.index;
            const unit = analysis.overrides[schedule.id]?.units?.[String(c.index)] ?? c.unit;
            return (
              <th
                key={c.index}
                scope="col"
                aria-sort="none"
                className={clsx(
                  'sticky top-0 z-10 min-w-28 border-b bg-surface-secondary p-0 text-start align-top font-normal first:start-0 first:z-20',
                  isOn ? 'border-oe-blue' : 'border-border',
                )}
              >
                <button
                  type="button"
                  aria-pressed={isOn}
                  onClick={() => { onCol(c.index); if (c.cite) onCite([c.cite]); }}
                  title={c.header}
                  className="block w-full max-w-56 px-2 py-1.5 text-start transition-colors hover:bg-surface-tertiary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-oe-blue"
                >
                  <span className="block truncate text-2xs font-semibold uppercase tracking-wide text-content-secondary">
                    {c.header || `#${c.index + 1}`}
                  </span>
                  <span className="mt-0.5 flex items-center gap-1">
                    {uncertain.has(c.index) && (
                      <AlertTriangle size={11} className="shrink-0 text-semantic-warning" aria-label={t('takeoff_schedules.uncertain_column', { defaultValue: 'The reader is unsure about this column' })} />
                    )}
                    <span className={clsx('truncate rounded px-1 text-2xs', c.role ? 'bg-oe-blue-subtle text-oe-blue-text' : 'bg-surface-primary text-content-tertiary')}>
                      {c.role ? t(`takeoff_schedules.role_${c.role}`, { defaultValue: humanize(c.role) }) : t('takeoff_schedules.role_none', { defaultValue: 'Not used' })}
                    </span>
                    {unit && <span className="rounded bg-surface-primary px-1 text-2xs text-content-tertiary">{unit}</span>}
                  </span>
                </button>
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
                          {t('takeoff_schedules.n_uncertain', { defaultValue: 'Unsure: {{n}}', n: tag.uncertain })}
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
