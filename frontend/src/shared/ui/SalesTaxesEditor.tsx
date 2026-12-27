// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Plus, X } from 'lucide-react';
import { taxesComplete, taxesText, wireRate, type SalesTax } from '@/shared/lib/salesTaxes';

const MAX_TAXES = 6;

/**
 * The taxes of one document, by name and rate. Edits are kept here until the
 * list is complete and the field is left, so a half-typed tax is never saved.
 */
export function SalesTaxesEditor({
  taxes,
  suggested = [],
  disabled = false,
  canAdd = true,
  onCommit,
  onComplete,
}: {
  taxes: SalesTax[];
  /** Taxes of the project's market, offered as one click when they differ. */
  suggested?: SalesTax[];
  disabled?: boolean;
  /** Whether a further tax may be added; false where the market prints one rate. */
  canAdd?: boolean;
  /** Saves the taxes; resolving to false says it failed, so the same values can be sent again. */
  onCommit: (taxes: SalesTax[]) => void | Promise<boolean>;
  /** Told whether what is typed could be saved, for a form with its own save button. */
  onComplete?: (complete: boolean) => void;
}) {
  const { t } = useTranslation();
  const [rows, setRows] = useState(taxes);
  const saved = JSON.stringify(taxes);
  const sent = useRef(saved);
  useEffect(() => {
    sent.current = saved;
    setRows(JSON.parse(saved) as SalesTax[]);
  }, [saved]);

  const complete = taxesComplete(rows);
  useEffect(() => onComplete?.(complete), [complete, onComplete]);

  const commit = (next: SalesTax[]) => {
    if (!taxesComplete(next)) return;
    const clean = next.map((tax) => ({ ...tax, label: tax.label.trim(), rate: wireRate(tax.rate) ?? tax.rate }));
    const text = JSON.stringify(clean);
    if (text === sent.current) return;
    sent.current = text;
    void onCommit(clean)?.then((ok) => {
      if (!ok && sent.current === text) sent.current = saved;
    });
  };
  const edit = (index: number, patch: Partial<SalesTax>) =>
    setRows(rows.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  const remove = (index: number) => {
    const next = rows.filter((_, i) => i !== index);
    setRows(next);
    commit(next);
  };

  const nameLabel = t('taxes.name', { defaultValue: 'Tax name' });
  const rateLabel = t('taxes.rate', { defaultValue: 'Rate, %' });
  return (
    <div className="space-y-2" data-testid="sales-taxes">
      {rows.map((row, i) => (
        <div key={i} className="flex items-center gap-2">
          <input
            className="oe-input min-w-0 flex-1"
            value={row.label}
            maxLength={30}
            disabled={disabled}
            aria-label={nameLabel}
            placeholder={nameLabel}
            onChange={(e) => edit(i, { label: e.target.value, code: '' })}
            onBlur={() => commit(rows)}
          />
          <input
            className="oe-input w-24 text-right tabular-nums"
            inputMode="decimal"
            value={row.rate}
            maxLength={8}
            disabled={disabled}
            aria-label={rateLabel}
            onChange={(e) => edit(i, { rate: e.target.value })}
            onBlur={() => commit(rows)}
          />
          <span className="text-sm text-content-tertiary" aria-hidden>%</span>
          {!disabled && rows.length > 1 && (
            <button
              type="button"
              className="flex h-8 w-8 items-center justify-center rounded-lg text-content-tertiary hover:bg-surface-secondary hover:text-semantic-error"
              aria-label={`${t('common.delete', { defaultValue: 'Delete' })} ${row.label}`.trim()}
              onClick={() => remove(i)}
            >
              <X size={14} />
            </button>
          )}
        </div>
      ))}
      {!disabled && !complete && (
        <p className="text-xs text-semantic-error" role="alert">
          {t('taxes.invalid', { defaultValue: 'Give every tax its own name and a rate from 0 to 100.' })}
        </p>
      )}
      {!disabled && (
        <div className="flex flex-wrap items-center gap-3">
          {canAdd && rows.length < MAX_TAXES && (
            <button
              type="button"
              className="inline-flex items-center gap-1 text-xs font-medium text-oe-blue hover:underline"
              onClick={() => setRows([...rows, { code: '', label: '', rate: '' }])}
            >
              <Plus size={12} />
              {t('taxes.add', { defaultValue: 'Add tax' })}
            </button>
          )}
          {suggested.length > 0 && (
            <button type="button" className="text-xs font-medium text-oe-blue hover:underline" onClick={() => onCommit(suggested)}>
              {t('taxes.use', { taxes: taxesText(suggested), defaultValue: 'Use {{taxes}}' })}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
