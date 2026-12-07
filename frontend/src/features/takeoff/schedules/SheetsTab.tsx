// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Sheet graph: every sheet with its title block, and the references between sheets as links you can follow. */

import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { ArrowRight, Search } from 'lucide-react';
import { Badge } from '@/shared/ui';
import { filterSheets, linkLabel, linksFrom, linksTo, sheetKinds, sheetLabel } from './lib';
import type { Cite, ScheduleAnalysis, SheetNode } from './types';

interface Props {
  analysis: ScheduleAnalysis;
  currentPage: number;
  onGoToPage: (page: number) => void;
  onCite: (cites: Cite[]) => void;
}

export function SheetsTab({ analysis, currentPage, onGoToPage, onCite }: Props) {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const [kind, setKind] = useState<string | null>(null);
  const kinds = useMemo(() => sheetKinds(analysis.sheets), [analysis.sheets]);
  const shown = useMemo(() => filterSheets(analysis.sheets, query, kind), [analysis.sheets, query, kind]);
  const kindLabel = (k: string) => t(`takeoff_schedules.sheet_kind_${k}`, { defaultValue: k.charAt(0).toUpperCase() + k.slice(1) });

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="shrink-0 space-y-2 border-b border-border-light p-3">
        <label className="relative block">
          <span className="sr-only">{t('takeoff_schedules.sheet_search', { defaultValue: 'Find a sheet' })}</span>
          <Search size={14} className="pointer-events-none absolute start-2.5 top-1/2 -translate-y-1/2 text-content-tertiary" aria-hidden="true" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t('takeoff_schedules.sheet_search', { defaultValue: 'Find a sheet' })}
            className="h-8 w-full rounded-lg border border-border bg-surface-primary ps-8 pe-2 text-xs text-content-primary placeholder:text-content-tertiary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
          />
        </label>
        {kinds.length > 1 && (
          <div className="flex flex-wrap gap-1" role="group" aria-label={t('takeoff_schedules.sheet_kind_filter', { defaultValue: 'Sheet type' })}>
            {[null, ...kinds].map((k) => (
              <button
                key={k ?? 'all'}
                type="button"
                aria-pressed={kind === k}
                onClick={() => setKind(k)}
                className={clsx(
                  'h-6 rounded-full px-2.5 text-2xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue',
                  kind === k ? 'bg-oe-blue text-content-inverse' : 'bg-surface-secondary text-content-secondary hover:bg-surface-tertiary',
                )}
              >
                {k === null ? t('takeoff_schedules.all', { defaultValue: 'All' }) : kindLabel(k)}
              </button>
            ))}
          </div>
        )}
      </div>

      {shown.length === 0 ? (
        <p className="p-6 text-center text-xs text-content-tertiary">
          {t('takeoff_schedules.no_sheets_match', { defaultValue: 'No sheet matches.' })}
        </p>
      ) : (
        <ul className="min-h-0 flex-1 divide-y divide-border-light overflow-y-auto" data-testid="schedule-sheet-list">
          {shown.map((s) => (
            <SheetRow
              key={s.page}
              sheet={s}
              active={s.page === currentPage}
              analysis={analysis}
              kindLabel={kindLabel}
              onGoToPage={onGoToPage}
              onCite={onCite}
            />
          ))}
        </ul>
      )}
    </div>
  );
}

function SheetRow({
  sheet, active, analysis, kindLabel, onGoToPage, onCite,
}: {
  sheet: SheetNode;
  active: boolean;
  analysis: ScheduleAnalysis;
  kindLabel: (k: string) => string;
  onGoToPage: (p: number) => void;
  onCite: Props['onCite'];
}) {
  const { t } = useTranslation();
  const out = linksFrom(analysis.links, sheet.page);
  const back = linksTo(analysis.links, sheet.page);
  const nSched = sheet.schedule_ids.length;
  return (
    <li className={clsx(active && 'bg-oe-blue-subtle/40')}>
      <button
        type="button"
        onClick={() => { onCite([]); onGoToPage(sheet.page); }}
        aria-current={active ? 'page' : undefined}
        className="flex w-full items-start gap-3 px-3 py-2.5 text-start transition-colors hover:bg-surface-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-oe-blue"
      >
        <span className="mt-0.5 flex h-6 min-w-6 items-center justify-center rounded-md bg-surface-secondary px-1 text-2xs font-semibold tabular-nums text-content-secondary">
          {sheet.page}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-content-primary">{sheetLabel(sheet)}</span>
          <span className="mt-1 flex flex-wrap items-center gap-1.5">
            <Badge size="sm" variant={sheet.kind === 'schedule' ? 'purple' : 'neutral'}>{kindLabel(sheet.kind)}</Badge>
            {sheet.scale && <span className="text-2xs tabular-nums text-content-tertiary">{sheet.scale.value}</span>}
            {sheet.revision && (
              <span className="text-2xs text-content-tertiary">
                {t('takeoff_schedules.revision', { defaultValue: 'Rev {{rev}}', rev: sheet.revision.value })}
              </span>
            )}
            {nSched > 0 && (
              <span className="text-2xs text-content-tertiary">
                {t('takeoff_schedules.n_schedules', { defaultValue: '{{count}} schedules', count: nSched })}
              </span>
            )}
          </span>
        </span>
      </button>
      {(out.length > 0 || back.length > 0) && (
        <div className="flex flex-wrap items-center gap-1.5 pb-2.5 ps-12 pe-3">
          {out.map((l, i) => (
            <button
              key={`o${i}`}
              type="button"
              disabled={l.target_page === null}
              title={l.target_page === null
                ? t('takeoff_schedules.link_unresolved', { defaultValue: 'No sheet with this number in the set' })
                : t('takeoff_schedules.link_follow', { defaultValue: 'Go to sheet {{sheet}}', sheet: l.target_sheet })}
              onClick={() => {
                if (l.target_page === null) return;
                onGoToPage(l.target_page);
              }}
              className="inline-flex h-6 items-center gap-1 rounded-md border border-border-light px-1.5 text-2xs text-content-secondary transition-colors hover:border-oe-blue hover:text-oe-blue-text disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
            >
              <ArrowRight size={11} className="rtl:rotate-180" aria-hidden="true" />
              <span className="tabular-nums">{linkLabel(l)}</span>
            </button>
          ))}
          {back.length > 0 && (
            <span className="text-2xs text-content-tertiary">
              {t('takeoff_schedules.referenced_from', { defaultValue: 'Referenced from' })}{' '}
              {back.map((l, i) => (
                <button
                  key={`b${i}`}
                  type="button"
                  onClick={() => onGoToPage(l.page)}
                  className="rounded px-0.5 font-medium tabular-nums text-oe-blue-text underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
                >
                  {l.page}
                  {i < back.length - 1 ? ',' : ''}
                </button>
              ))}
            </span>
          )}
        </div>
      )}
    </li>
  );
}
