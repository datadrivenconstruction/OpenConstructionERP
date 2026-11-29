// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Resource breakdown of one cost item, shown inside the expanded row on
// /costs. Numbers and units never wrap; only the resource name truncates.
// A resource that is an abstract catalogue entry shows its variant count and
// price range, and opens into the variant list sorted by price.

import { Fragment, useState, type ReactElement } from 'react';
import { ChevronDown, Layers } from 'lucide-react';
import { fmtFixed } from '@/shared/lib/formatters';
import type { CostVariant, VariantStats } from './api';
import { componentDisplayNumbers } from './costComponentDisplay';
import { summarizeResourceVariants, visibleVariantWindow, type ResourceVariantSummary } from './resourceVariants';

export interface CostResourceRow {
  name: string;
  type?: string;
  unit?: string;
  unit_localized?: string;
  quantity?: number | string;
  unit_rate?: number | string;
  cost?: number | string;
  available_variants?: CostVariant[] | null;
  available_variant_stats?: VariantStats | null;
  /** Machine class of an equipment line, e.g. "Excavators". */
  machine_class?: string;
  /** Grade of an operator line. */
  grade?: string;
}

type TFn = ReturnType<typeof import('react-i18next').useTranslation>['t'];

/** Dot colour per resource type, shared with the cost breakdown bar above. */
const TYPE_DOT: Record<string, string> = {
  labor: 'bg-semantic-warning',
  material: 'bg-semantic-success',
  equipment: 'bg-oe-blue',
  operator: 'bg-oe-purple',
  electricity: 'bg-semantic-info',
  other: 'bg-content-quaternary',
};

const COLLAPSED_LIMIT = 8;

/** The line under a resource name: machine class or operator grade. */
function resourceDetail(t: TFn, comp: CostResourceRow): string {
  if (comp.machine_class) return comp.machine_class;
  if (comp.grade) return t('costs.resource_grade', { defaultValue: 'Grade {{grade}}', grade: comp.grade });
  return '';
}

function typeLabel(t: TFn, type: string): string {
  return t(`costs.component_${type}`, { defaultValue: type.charAt(0).toUpperCase() + type.slice(1) });
}

function TypeTag({ type, t }: { type: string; t: TFn }) {
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-xs text-content-secondary">
      <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${TYPE_DOT[type] ?? TYPE_DOT.other}`} aria-hidden />
      {typeLabel(t, type)}
    </span>
  );
}

function VariantChip({
  summary,
  open,
  onToggle,
  money,
  t,
}: {
  summary: ResourceVariantSummary;
  open: boolean;
  onToggle: () => void;
  money: (n: number) => string;
  t: TFn;
}) {
  return (
    <button
      type="button"
      onClick={(e) => { e.stopPropagation(); onToggle(); }}
      aria-expanded={open}
      title={open
        ? t('costs.resource_hide_variants', { defaultValue: 'Hide variants' })
        : t('costs.resource_show_variants', { defaultValue: 'Show variants' })}
      className="inline-flex h-5 max-w-full items-center gap-1 rounded-full bg-oe-blue-subtle px-2 text-2xs font-medium text-oe-blue-text transition-colors hover:bg-oe-blue-subtle/70"
    >
      <Layers size={12} className="shrink-0" aria-hidden />
      <span className="whitespace-nowrap">
        {t('costs.variants_count', { count: summary.count, defaultValue: '{{count}} variants' })}
      </span>
      <span className="truncate whitespace-nowrap font-normal tabular-nums">
        {money(summary.min)} – {money(summary.max)}
      </span>
      <ChevronDown size={12} className={`shrink-0 transition-transform ${open ? 'rotate-180' : ''}`} aria-hidden />
    </button>
  );
}

function VariantList({
  summary,
  unitRate,
  money,
  t,
}: {
  summary: ResourceVariantSummary;
  unitRate: number;
  money: (n: number) => string;
  t: TFn;
}) {
  const [showAll, setShowAll] = useState(false);
  const { sorted, rateVariantIndex, rateInsertIndex, min, max } = summary;
  const canCollapse = sorted.length > COLLAPSED_LIMIT;
  const [from, to] = showAll ? [0, sorted.length] : visibleVariantWindow(summary, COLLAPSED_LIMIT);
  const span = max - min;
  const bar = (price: number) => (
    <span className="hidden h-1 w-16 shrink-0 overflow-hidden rounded-full bg-surface-tertiary sm:block" aria-hidden>
      <span
        className="block h-full rounded-full bg-oe-blue/60"
        style={{ width: `${span > 0 ? Math.max(4, Math.min(100, ((price - min) / span) * 100)) : 4}%` }}
      />
    </span>
  );
  const rateRow = (
    <li key="__rate" className="flex items-center gap-3 bg-oe-blue-subtle/40 px-3 py-1.5">
      <span className="min-w-0 flex-1 truncate text-xs font-medium text-oe-blue-text">
        {t('costs.resource_rate_marker', { defaultValue: 'Rate in this item' })}
      </span>
      {bar(unitRate)}
      <span className="shrink-0 whitespace-nowrap text-right text-xs font-medium tabular-nums text-oe-blue-text">
        {money(unitRate)}
      </span>
    </li>
  );
  const items: ReactElement[] = [];
  for (let i = from; i < to; i += 1) {
    if (i === rateInsertIndex) items.push(rateRow);
    const v = sorted[i]!;
    const inRate = i === rateVariantIndex;
    items.push(
      <li
        key={`${v.index}-${v.label}`}
        className={`flex items-center gap-3 px-3 py-1.5 ${inRate ? 'bg-oe-blue-subtle/40' : ''}`}
      >
        <span className="min-w-0 flex-1 truncate text-xs text-content-primary" title={v.full_label || v.label}>
          {v.label}
        </span>
        {inRate && (
          <span className="inline-flex h-5 shrink-0 items-center rounded-full bg-oe-blue-subtle px-2 text-2xs font-medium text-oe-blue-text">
            {t('costs.resource_variant_in_rate', { defaultValue: 'In rate' })}
          </span>
        )}
        {bar(v.price)}
        <span className="shrink-0 whitespace-nowrap text-right text-xs tabular-nums text-content-primary">
          {money(v.price)}
        </span>
      </li>,
    );
  }
  if (rateInsertIndex !== null && rateInsertIndex === to) items.push(rateRow);

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-2xs text-content-tertiary">
        {summary.commonStart && (
          <span className="min-w-0 max-w-full truncate text-xs font-medium text-content-secondary" title={summary.commonStart}>
            {summary.commonStart}
          </span>
        )}
        <span className="whitespace-nowrap">
          {t('costs.variant_median', { defaultValue: 'Median' })}{' '}
          <span className="font-medium tabular-nums text-content-secondary">{money(summary.median)}</span>
        </span>
        <span className="whitespace-nowrap">
          {t('costs.variant_mean', { defaultValue: 'Mean' })}{' '}
          <span className="font-medium tabular-nums text-content-secondary">{money(summary.mean)}</span>
        </span>
        <span>{t('costs.resource_variant_default_hint', { defaultValue: 'An estimate takes the mean until you pick a variant' })}</span>
      </div>
      {summary.scale !== null && (
        <p className="text-2xs text-content-tertiary">
          {t('costs.variant_scale_note', {
            defaultValue: 'The base lists these prices on another price level; they are shown multiplied by {{factor}} to match its rates.',
            factor: fmtFixed(summary.scale, 3),
          })}
        </p>
      )}
      <ul className="divide-y divide-border-light overflow-hidden rounded-lg border border-border-light bg-surface-primary">
        {items}
      </ul>
      {canCollapse && (
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); setShowAll((s) => !s); }}
          className="rounded-lg px-2 py-0.5 text-2xs font-medium text-oe-blue-text transition-colors hover:bg-oe-blue-subtle"
        >
          {showAll
            ? t('costs.variant_show_less', { defaultValue: 'Show less' })
            : t('costs.variant_show_all', { defaultValue: 'Show all {{count}}', count: sorted.length })}
        </button>
      )}
    </div>
  );
}

export function CostResourceTable({
  components,
  money,
  t,
}: {
  components: CostResourceRow[];
  money: (n: number) => string;
  t: TFn;
}) {
  const [open, setOpen] = useState<Set<number>>(() => new Set());
  const toggle = (i: number) => setOpen((prev) => {
    const next = new Set(prev);
    if (next.has(i)) next.delete(i);
    else next.add(i);
    return next;
  });

  const rows = components.map((comp, i) => {
    // Component numbers arrive as Decimal strings and `cost` is often
    // absent; componentDisplayNumbers coerces and derives qty x rate.
    const nums = componentDisplayNumbers(comp);
    return {
      comp,
      i,
      ...nums,
      type: comp.type || 'other',
      unit: comp.unit_localized || comp.unit || '',
      variants: summarizeResourceVariants(comp, nums.unitRate),
      detailLine: resourceDetail(t, comp),
    };
  });

  // w-0 min-w-full: the panel takes the width it is given and never widens
  // the surrounding costs table, so names truncate instead of figures.
  return (
    <div className="w-0 min-w-full overflow-hidden rounded-xl border border-border-light bg-surface-primary" data-testid="cost-resource-table">
      {/* Wide screens: one row per resource, numbers in fixed-width columns. */}
      <table className="oe-table-compact hidden w-full sm:table">
        <thead>
          <tr>
            <th className="w-full">{t('costs.resource', { defaultValue: 'Resource' })}</th>
            <th className="whitespace-nowrap">{t('costs.type', { defaultValue: 'Type' })}</th>
            <th className="whitespace-nowrap text-right">{t('costs.qty', { defaultValue: 'Qty' })}</th>
            <th className="whitespace-nowrap text-right">{t('costs.unit_rate', { defaultValue: 'Unit Rate' })}</th>
            <th className="whitespace-nowrap text-right">{t('costs.cost', { defaultValue: 'Cost' })}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ comp, i, qty, unitRate, lineCost, type, unit, variants, detailLine }) => (
            <Fragment key={`${comp.name}-${type}-${i}`}>
              <tr className="align-top">
                <td className="max-w-0">
                  <div className="truncate text-content-primary" title={comp.name}>{comp.name}</div>
                  {detailLine && <div className="truncate text-2xs text-content-tertiary" title={detailLine}>{detailLine}</div>}
                  {variants && (
                    <div className="mt-1">
                      <VariantChip summary={variants} open={open.has(i)} onToggle={() => toggle(i)} money={money} t={t} />
                    </div>
                  )}
                </td>
                <td><TypeTag type={type} t={t} /></td>
                <td
                  className="whitespace-nowrap text-right tabular-nums text-content-secondary"
                  title={qty > 0 || !variants ? undefined : t('costs.resource_qty_not_in_base', { defaultValue: 'The base gives no quantity for this resource' })}
                >
                  {qty > 0 ? fmtFixed(qty, 2) : '—'}
                  {qty > 0 && unit && <span className="ml-1 text-content-tertiary">{unit}</span>}
                </td>
                <td className="whitespace-nowrap text-right tabular-nums text-content-secondary">
                  {unitRate > 0 ? money(unitRate) : '—'}
                </td>
                <td className="whitespace-nowrap text-right font-medium tabular-nums text-content-primary">
                  {lineCost > 0 ? money(lineCost) : '—'}
                </td>
              </tr>
              {variants && open.has(i) && (
                <tr>
                  <td colSpan={5} className="bg-surface-secondary/60">
                    <div className="w-0 min-w-full">
                      <VariantList summary={variants} unitRate={unitRate} money={money} t={t} />
                    </div>
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>

      {/* Phones: stacked, name on top, the figures on one line below. */}
      <ul className="divide-y divide-border-light sm:hidden">
        {rows.map(({ comp, i, qty, unitRate, lineCost, type, unit, variants, detailLine }) => (
          <li key={`${comp.name}-${type}-${i}`} className="space-y-1 px-3 py-2">
            <div className="flex items-start gap-3">
              <span className="min-w-0 flex-1 truncate text-sm text-content-primary" title={comp.name}>{comp.name}</span>
              <span className="shrink-0 whitespace-nowrap text-sm font-medium tabular-nums text-content-primary">
                {lineCost > 0 ? money(lineCost) : '—'}
              </span>
            </div>
            <div className="flex items-center gap-2 text-xs text-content-tertiary">
              <TypeTag type={type} t={t} />
              {detailLine && <span className="min-w-0 max-w-[40%] truncate">{detailLine}</span>}
              <span className="min-w-0 truncate whitespace-nowrap tabular-nums">
                {qty > 0
                  ? `${fmtFixed(qty, 2)}${unit ? ` ${unit}` : ''}${unitRate > 0 ? ` × ${money(unitRate)}` : ''}`
                  : unitRate > 0 ? `${money(unitRate)}${unit ? ` / ${unit}` : ''}` : '—'}
              </span>
            </div>
            {variants && (
              <div className="space-y-2">
                <VariantChip summary={variants} open={open.has(i)} onToggle={() => toggle(i)} money={money} t={t} />
                {open.has(i) && <VariantList summary={variants} unitRate={unitRate} money={money} t={t} />}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
