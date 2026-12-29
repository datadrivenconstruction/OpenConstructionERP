// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The line beside an estimate total that says what the total leaves out.
 *
 * The backend sends the same flags with every total. This component turns them
 * into one sentence per missing thing, with the way to the exchange rates when
 * a rate is what is missing. A complete total renders nothing.
 */
import type { SyntheticEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { AlertTriangle } from 'lucide-react';
import clsx from 'clsx';
import { fmtList, fmtNumber } from '@/shared/lib/formatters';
import { currencyFractionDigits, toNum } from '@/shared/lib/money';

export interface MissingRateAmount {
  currency: string;
  /** Decimal as a string, in `currency`. */
  amount: string | number;
  position_count?: number;
}

export interface UnresolvedMarkup {
  id?: string | null;
  name: string;
  reason?: string;
  detail?: string;
}

/** What a total leaves out. Null or absent on data written before the flags existed. */
export interface TotalFlags {
  is_total_complete?: boolean | null;
  fx_missing?: MissingRateAmount[] | null;
  blended_currencies?: string[] | null;
  unresolved_markups?: UnresolvedMarkup[] | null;
  unreadable_lines?: string[] | null;
}

/** Flags for a comparison side, which carries only its missing rates. */
export function flagsFromMissingRates(missing: MissingRateAmount[] | null | undefined): TotalFlags {
  return { is_total_complete: !missing?.length, fx_missing: missing };
}

/** Flags of a figure added up from several totals: amounts of one currency are summed. */
export function mergeTotalFlags(parts: readonly (TotalFlags | null | undefined)[]): TotalFlags {
  const open = parts.filter((p): p is TotalFlags => p?.is_total_complete === false);
  const amounts = new Map<string, number>();
  for (const m of open.flatMap((p) => p.fx_missing ?? [])) {
    amounts.set(m.currency, (amounts.get(m.currency) ?? 0) + toNum(m.amount));
  }
  return {
    is_total_complete: open.length === 0,
    fx_missing: [...amounts].map(([currency, amount]) => ({ currency, amount })),
    blended_currencies: [...new Set(open.flatMap((p) => p.blended_currencies ?? []))],
    unresolved_markups: open.flatMap((p) => p.unresolved_markups ?? []),
    unreadable_lines: open.flatMap((p) => p.unreadable_lines ?? []),
  };
}

/** Ordinals written out before the list is cut; the tooltip keeps them all. */
const MAX_ORDINALS = 5;

/** Keeps a number with its currency code in one piece inside right-to-left text. */
function isolate(value: string): string {
  return typeof document !== 'undefined' && document.documentElement.dir === 'rtl' ? `\u2068${value}\u2069` : value;
}

const stop = (e: SyntheticEvent) => e.stopPropagation();

/** The way to the project's exchange rates; safe inside a clickable row. */
export function ExchangeRatesLink({ projectId, className }: { projectId: string; className?: string }) {
  const { t } = useTranslation();
  return (
    <Link
      to={`/projects/${projectId}/settings#fx-rates`}
      onClick={stop}
      onKeyDown={stop}
      className={clsx('font-medium underline underline-offset-2 hover:no-underline', className)}
    >
      {t('boq.left_out_set_rate', { defaultValue: 'Set exchange rate' })}
    </Link>
  );
}

export interface IncompleteTotalNoticeProps {
  flags: TotalFlags | null | undefined;
  /** Project whose exchange rates apply; without it the notice carries no link. */
  projectId?: string | null;
  /** The figure beside the notice is a rate per unit, not a total. */
  perUnit?: boolean;
  className?: string;
}

export function IncompleteTotalNotice({ flags, projectId, perUnit = false, className }: IncompleteTotalNoticeProps) {
  const { t } = useTranslation();
  if (!flags || flags.is_total_complete !== false) return null;

  const missing = flags.fx_missing ?? [];
  const blended = flags.blended_currencies ?? [];
  const markups = flags.unresolved_markups ?? [];
  const ordinals = flags.unreadable_lines ?? [];

  const lines: { key: string; text: string; title?: string }[] = missing.map((m) => {
    const values = {
      amount: isolate(fmtNumber(m.amount, currencyFractionDigits(m.currency))),
      currency: isolate(m.currency),
    };
    return {
      key: `fx-${m.currency}`,
      text: perUnit
        ? t('boq.left_out_fx_per_unit', {
            defaultValue: 'Not in the unit rate, no exchange rate: {{amount}} {{currency}}',
            ...values,
          })
        : t('boq.left_out_fx', {
            defaultValue: 'Not in the total, no exchange rate: {{amount}} {{currency}}',
            ...values,
          }),
    };
  });
  if (blended.length > 0) {
    lines.push({
      key: 'blended',
      text: t('boq.left_out_blended', {
        defaultValue: 'Added without conversion, the project has no currency: {{currencies}}',
        currencies: isolate(fmtList(blended)),
      }),
    });
  }
  markups.forEach((m, i) => {
    lines.push({
      key: `markup-${m.id ?? i}`,
      text: t('boq.left_out_markup', {
        defaultValue: 'Not in the total, unreadable markup: {{name}}',
        name: m.name,
      }),
      title: m.detail || undefined,
    });
  });
  if (ordinals.length > 0) {
    const shown = fmtList(ordinals.slice(0, MAX_ORDINALS));
    lines.push({
      key: 'lines',
      text: t('boq.left_out_lines', {
        defaultValue: 'Not in the total, unreadable amount: {{ordinals}}',
        ordinals: isolate(ordinals.length > MAX_ORDINALS ? `${shown} …` : shown),
      }),
      title: ordinals.length > MAX_ORDINALS ? fmtList(ordinals) : undefined,
    });
  }
  if (lines.length === 0) {
    lines.push({ key: 'incomplete', text: t('boq.left_out_unknown', { defaultValue: 'This total is incomplete' }) });
  }

  return (
    <div
      role="status"
      data-testid="incomplete-total"
      className={clsx(
        'flex min-w-0 items-start gap-1 whitespace-normal text-start text-2xs font-normal text-semantic-warning',
        className,
      )}
    >
      <AlertTriangle size={12} className="mt-0.5 shrink-0" aria-hidden />
      <div className="min-w-0 break-words">
        {lines.map((line) => (
          <div key={line.key} title={line.title}>
            {line.text}
          </div>
        ))}
        {projectId && missing.length > 0 && <ExchangeRatesLink projectId={projectId} />}
      </div>
    </div>
  );
}
