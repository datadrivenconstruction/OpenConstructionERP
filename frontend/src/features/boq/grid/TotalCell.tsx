// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The Total cell of a line. When part of the line is in a currency the project
 * has no exchange rate for, that money is not in the figure: the cell names the
 * currency and opens the project's exchange rates.
 */
import type { ICellRendererParams } from 'ag-grid-community';
import { AlertTriangle } from 'lucide-react';
import { fmtList, fmtNumber } from '@/shared/lib/formatters';
import { currencyFractionDigits } from '@/shared/lib/money';
import type { MissingRateAmount } from '@/shared/ui/IncompleteTotalNotice';
import type { BOQColumnContext } from './columnDefs';

/** The amounts of a line still without a usable rate; a rate typed since the last read clears its own. */
export function openMissingRates(
  missing: MissingRateAmount[] | null | undefined,
  fxRates: BOQColumnContext['fxRates'],
): MissingRateAmount[] {
  const rated = new Set((fxRates ?? []).filter((r) => Number(r.rate) > 0).map((r) => r.currency.trim().toUpperCase()));
  return (missing ?? []).filter((m) => !rated.has(m.currency.trim().toUpperCase()));
}

export function TotalCellRenderer(params: ICellRendererParams) {
  const { data, valueFormatted } = params;
  const ctx = params.context as (BOQColumnContext & { onOpenFxRateSettings?: () => void }) | undefined;
  const missing = data?._isSection || data?._isFooter ? [] : openMissingRates(data?.fx_missing, ctx?.fxRates);
  if (!ctx || missing.length === 0) return <>{valueFormatted}</>;

  const text = missing
    .map((m) =>
      ctx.t('boq.left_out_fx', {
        defaultValue: 'Not in the total, no exchange rate: {{amount}} {{currency}}',
        amount: fmtNumber(m.amount, currencyFractionDigits(m.currency)),
        currency: m.currency,
      }),
    )
    .join('\n');
  const badge = (
    <>
      <AlertTriangle size={11} className="shrink-0" aria-hidden />
      <span className="truncate">{fmtList(missing.map((m) => m.currency))}</span>
    </>
  );
  const look = 'inline-flex min-w-0 items-center gap-0.5 rounded bg-semantic-warning-bg px-1 text-2xs font-semibold leading-4 text-semantic-warning';
  return (
    <span className="flex h-full items-center justify-end gap-1">
      {ctx.onOpenFxRateSettings ? (
        <button
          type="button"
          data-testid="line-left-out"
          title={`${text}\n${ctx.t('boq.left_out_set_rate', { defaultValue: 'Set exchange rate' })}`}
          aria-label={`${text}. ${ctx.t('boq.left_out_set_rate', { defaultValue: 'Set exchange rate' })}`}
          onClick={(e) => {
            e.stopPropagation();
            ctx.onOpenFxRateSettings?.();
          }}
          className={`${look} hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-semantic-warning`}
        >
          {badge}
        </button>
      ) : (
        <span role="note" data-testid="line-left-out" title={text} aria-label={text} className={look}>
          {badge}
        </span>
      )}
      <span className="shrink-0">{valueFormatted}</span>
    </span>
  );
}
