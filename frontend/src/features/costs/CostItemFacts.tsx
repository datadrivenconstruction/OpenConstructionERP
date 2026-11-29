// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// What a cost-base work item says beyond its rate, shown in the expanded row on
// /costs: MasterFormat, crew, mass, price date, labour hours by trade and the
// scope of work. Every figure comes from a parquet column; absent ones are not
// rendered at all, so a base that lacks them shows nothing new.

import type { ReactNode } from 'react';
import { DateDisplay } from '@/shared/ui';
import { fmtFixed } from '@/shared/lib/formatters';
import type { CostItemMetadata } from './api';

type TFn = ReturnType<typeof import('react-i18next').useTranslation>['t'];

function positive(n: unknown): number | null {
  const x = Number(n);
  return Number.isFinite(x) && x > 0 ? x : null;
}

/** Labour hours per unit by trade, or null when the base carries no split. */
export function laborHoursSplit(meta: CostItemMetadata): { key: string; hours: number }[] | null {
  const parts = [
    { key: 'workers', hours: positive(meta.labor_hours_workers) },
    { key: 'operators', hours: positive(meta.labor_hours_operators) },
    { key: 'engineers', hours: positive(meta.labor_hours_engineers) },
  ].filter((p): p is { key: string; hours: number } => p.hours !== null);
  return parts.length ? parts : null;
}

export function scopeSteps(meta: CostItemMetadata): string[] {
  const raw = meta.scope_of_work;
  return Array.isArray(raw) ? raw.filter((s): s is string => typeof s === 'string' && s.trim().length > 0) : [];
}

function Fact({ label, children, title }: { label: string; children: ReactNode; title?: string }) {
  return (
    <div className="flex min-w-0 items-baseline gap-1.5 whitespace-nowrap rounded-lg border border-border-light bg-surface-primary px-2 py-1" title={title}>
      <span className="text-2xs text-content-tertiary">{label}</span>
      <span className="min-w-0 truncate text-xs font-medium tabular-nums text-content-primary">{children}</span>
    </div>
  );
}

export function CostItemFactStrip({
  meta,
  classification,
  priceAsOf,
  t,
}: {
  meta: CostItemMetadata;
  classification: Record<string, string>;
  priceAsOf?: string | null;
  t: TFn;
}) {
  const people = positive(meta.people_per_day);
  const mass = positive(meta.mass_value);
  const massUnit = typeof meta.mass_unit === 'string' ? meta.mass_unit : '';
  const mf = classification.masterformat;
  const mfTitle = classification.masterformat_title;
  if (!people && !(mass && massUnit) && !mf && !priceAsOf) return null;
  return (
    <div className="mb-3 flex flex-wrap gap-2" data-testid="cost-item-facts">
      {mf && (
        <Fact label={t('costs.fact_masterformat', { defaultValue: 'MasterFormat' })} title={mfTitle ? `${mf} ${mfTitle}` : mf}>
          <span className="font-mono">{mf}</span>
          {mfTitle && <span className="ml-1.5 font-normal text-content-secondary">{mfTitle}</span>}
        </Fact>
      )}
      {people && (
        <Fact label={t('costs.fact_people_per_day', { defaultValue: 'Crew per day' })}>
          {fmtFixed(people, people % 1 ? 1 : 0)}
        </Fact>
      )}
      {mass && massUnit && (
        <Fact label={t('costs.fact_mass', { defaultValue: 'Mass' })}>
          {fmtFixed(mass, mass % 1 ? 2 : 0)}
          <span className="ml-1 font-normal text-content-tertiary">{massUnit}</span>
        </Fact>
      )}
      {priceAsOf && (
        <Fact label={t('costs.fact_price_date', { defaultValue: 'Prices as of' })}>
          <DateDisplay value={priceAsOf} />
        </Fact>
      )}
    </div>
  );
}

/** "Workers 8.2 h · Operators 4.9 h" under the labour card. */
export function LaborHoursSplit({ meta, t }: { meta: CostItemMetadata; t: TFn }) {
  const split = laborHoursSplit(meta);
  if (!split) return null;
  return (
    <div className="mt-0.5 space-y-0.5 text-2xs text-content-tertiary" data-testid="labor-hours-split">
      {split.map((p) => (
        <div key={p.key} className="flex justify-between gap-2 whitespace-nowrap">
          <span className="truncate">
            {t(`costs.labor_hours_${p.key}`, {
              defaultValue: p.key === 'workers' ? 'Workers' : p.key === 'operators' ? 'Operators' : 'Engineers',
            })}
          </span>
          <span className="tabular-nums text-content-secondary">
            {t('costs.labor_hours_short', { defaultValue: '{{hours}} hrs', hours: fmtFixed(p.hours, 1) })}
          </span>
        </div>
      ))}
    </div>
  );
}

export function ScopeOfWork({ steps, t }: { steps: string[]; t: TFn }) {
  if (!steps.length) return null;
  return (
    <section className="mb-4" data-testid="cost-scope-of-work">
      <h4 className="oe-overline mb-1.5">{t('costs.scope_of_work', { defaultValue: 'Scope of work' })}</h4>
      <ol className="space-y-1 rounded-xl border border-border-light bg-surface-primary px-3 py-2">
        {steps.map((step, i) => (
          <li key={`${i}-${step}`} className="flex gap-2 text-xs text-content-primary">
            <span className="w-4 shrink-0 text-right tabular-nums text-content-tertiary">{i + 1}</span>
            <span className="min-w-0">{step}</span>
          </li>
        ))}
      </ol>
    </section>
  );
}
