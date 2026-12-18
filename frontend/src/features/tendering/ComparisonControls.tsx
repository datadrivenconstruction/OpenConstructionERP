// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The controls above the price comparison: which sections and lines are in
 * view, and the per-bidder totals over exactly those lines, with the distance
 * to the lowest complete bid and to our own estimate.
 */

import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Search, Trophy } from 'lucide-react';

import { fmtPercent } from '@/shared/lib/formatters';
import { formatCurrency } from '@/shared/lib/money';

import type { ScopeTotals, SectionOption } from './comparisonView';

export function sectionLabel(s: Pick<SectionOption, 'ordinal' | 'title' | 'id'>, none: string): string {
  if (!s.id) return none;
  return [s.ordinal, s.title].filter(Boolean).join(' ') || none;
}

/** Multi-select of bill sections with "all" and a search box. */
export function SectionPicker({
  options,
  value,
  onChange,
}: {
  options: SectionOption[];
  value: Set<string> | null;
  onChange: (next: Set<string> | null) => void;
}) {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const none = t('tendering.compare.no_section', { defaultValue: 'Without section' });
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return q ? options.filter((o) => sectionLabel(o, none).toLowerCase().includes(q)) : options;
  }, [options, query, none]);
  const isOn = (id: string) => value === null || value.has(id);
  const toggle = (id: string) => {
    const next = new Set(value ?? options.map((o) => o.id));
    if (next.has(id)) next.delete(id);
    else next.add(id);
    onChange(next.size === options.length ? null : next);
  };
  const summary =
    value === null
      ? t('tendering.compare.sections_all', { defaultValue: 'All sections' })
      : t('tendering.compare.sections_some', {
          defaultValue: 'Sections: {{n}} of {{total}}',
          n: value.size,
          total: options.length,
        });

  return (
    <details className="relative" data-testid="section-picker">
      <summary className="oe-input oe-input-sm cursor-pointer list-none select-none whitespace-nowrap">{summary}</summary>
      <div className="absolute left-0 z-30 mt-1 w-72 rounded-lg border border-border-light bg-surface-primary p-2 shadow-lg">
        {options.length > 8 && (
          <input
            className="oe-input oe-input-sm mb-2 w-full"
            value={query}
            placeholder={t('common.search', { defaultValue: 'Search' })}
            aria-label={t('common.search', { defaultValue: 'Search' })}
            onChange={(e) => setQuery(e.target.value)}
          />
        )}
        <label className="flex items-center gap-2 border-b border-border-light pb-1 text-xs font-medium">
          <input
            type="checkbox"
            checked={value === null}
            onChange={() => onChange(value === null ? new Set() : null)}
          />
          {t('tendering.compare.sections_all', { defaultValue: 'All sections' })}
        </label>
        <ul className="max-h-64 overflow-y-auto pt-1">
          {shown.map((o) => (
            <li key={o.id || '-'}>
              <label className="flex items-center gap-2 py-0.5 text-xs">
                <input type="checkbox" checked={isOn(o.id)} onChange={() => toggle(o.id)} />
                <span className="truncate" title={sectionLabel(o, none)}>
                  {sectionLabel(o, none)}
                </span>
                <span className="ml-auto text-content-tertiary">{o.lines}</span>
              </label>
            </li>
          ))}
        </ul>
      </div>
    </details>
  );
}

export function SearchBox({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const { t } = useTranslation();
  const label = t('tendering.compare.search', { defaultValue: 'Find a line by text or number' });
  return (
    <span className="relative inline-flex items-center">
      <Search size={12} className="pointer-events-none absolute left-2 text-content-tertiary" />
      <input
        type="search"
        className="oe-input oe-input-sm w-56 pl-6"
        value={value}
        placeholder={label}
        aria-label={label}
        onChange={(e) => onChange(e.target.value)}
      />
    </span>
  );
}

function signed(n: number, currency: string): string {
  return `${n > 0 ? '+' : ''}${formatCurrency(n, currency)}`;
}

function signedPct(n: number): string {
  return `${n > 0 ? '+' : ''}${fmtPercent(n)}`;
}

/** Per-bidder totals over the lines in view, the lowest complete bid first in mind. */
export function ComparisonSummary({
  totals,
  currency,
  scopeText,
}: {
  totals: ScopeTotals;
  currency: string;
  scopeText: string;
}) {
  const { t } = useTranslation();
  return (
    <div className="mb-3" data-testid="comparison-summary">
      <p className="mb-1.5 text-xs text-content-tertiary">{scopeText}</p>
      <div className="grid gap-2 [grid-template-columns:repeat(auto-fill,minmax(11.5rem,1fr))]">
        <div className="rounded-lg border border-border-light bg-surface-secondary/40 p-2">
          <div className="text-xs text-content-secondary">
            {t('tendering.compare.our_estimate', { defaultValue: 'Our estimate' })}
          </div>
          <div className="text-sm font-semibold tabular-nums">{formatCurrency(totals.budget, currency)}</div>
        </div>
        {totals.bids.map((b) => {
          const lowest = totals.lowestBidId === b.bid_id;
          return (
            <div
              key={b.bid_id}
              data-testid={`summary-${b.bid_id}`}
              className={`rounded-lg border p-2 ${
                lowest ? 'border-semantic-success bg-semantic-success-bg/40' : 'border-border-light'
              }`}
            >
              <div className="flex items-center gap-1 text-xs text-content-secondary">
                <span className="truncate" title={b.company_name}>
                  {b.company_name}
                </span>
                {lowest && (
                  <span className="ml-auto inline-flex items-center gap-0.5 font-medium text-semantic-success">
                    <Trophy size={11} />
                    {t('tendering.compare.lowest', { defaultValue: 'Lowest' })}
                  </span>
                )}
              </div>
              <div className="text-sm font-semibold tabular-nums">
                {b.priced === 0 ? '-' : formatCurrency(b.total, b.currency || currency)}
              </div>
              {!lowest && b.deltaToLowest !== null && b.deltaToLowestPct !== null && (
                <div className="text-2xs tabular-nums text-content-secondary">
                  {t('tendering.compare.vs_lowest', {
                    defaultValue: 'To lowest: {{amount}} ({{pct}})',
                    amount: signed(b.deltaToLowest, b.currency || currency),
                    pct: signedPct(b.deltaToLowestPct),
                  })}
                </div>
              )}
              {b.deltaToBudget !== null && b.deltaToBudgetPct !== null && (
                <div
                  className={`text-2xs tabular-nums ${
                    !b.complete ? 'text-content-secondary' : b.deltaToBudget > 0 ? 'text-semantic-error' : 'text-semantic-success'
                  }`}
                >
                  {t('tendering.compare.vs_estimate', {
                    defaultValue: 'To our estimate: {{amount}} ({{pct}})',
                    amount: signed(b.deltaToBudget, b.currency || currency),
                    pct: signedPct(b.deltaToBudgetPct),
                  })}
                </div>
              )}
              {b.missing > 0 && (
                <div className="text-2xs font-medium text-semantic-warning">
                  {t('tendering.compare.not_priced_n', {
                    defaultValue: 'Not priced: {{n}}',
                    n: b.missing,
                  })}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
