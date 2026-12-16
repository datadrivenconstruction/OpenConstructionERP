import { useTranslation } from 'react-i18next';
import { WideModalField } from '@/shared/ui/WideModal';
import type { EInvoiceKind, EInvoiceKindForm, EarlierInvoice } from './einvoiceKind';
import { selectedEarlier } from './einvoiceKind';

const KINDS: EInvoiceKind[] = ['invoice', 'partial', 'final', 'credit'];
const DEFAULT_LABEL: Record<EInvoiceKind, string> = {
  invoice: 'Invoice',
  partial: 'Partial invoice',
  final: 'Final invoice',
  credit: 'Credit note',
};

interface Props {
  form: EInvoiceKindForm;
  candidates: EarlierInvoice[];
  inputCls: string;
  onChange: (patch: Partial<EInvoiceKindForm>) => void;
}

/** Invoice kind, performance period and, on a final invoice, the earlier invoices to deduct. */
export function EInvoiceKindFields({ form, candidates, inputCls, onChange }: Props) {
  const { t } = useTranslation();
  const chosen = new Set(selectedEarlier(form, candidates).map((c) => c.number));
  const toggle = (number: string) => {
    const next = new Set(chosen);
    if (next.has(number)) next.delete(number);
    else next.add(number);
    onChange({ preceding_numbers: candidates.filter((c) => next.has(c.number)).map((c) => c.number) });
  };
  return (
    <>
      <WideModalField label={t('finance.einvoice.kindLabel', { defaultValue: 'Invoice kind' })}>
        <select
          value={form.einvoice_kind}
          onChange={(e) => onChange({ einvoice_kind: e.target.value as EInvoiceKind })}
          className={inputCls}
          aria-label={t('finance.einvoice.kindLabel', { defaultValue: 'Invoice kind' })}
        >
          {KINDS.map((k) => (
            <option key={k} value={k}>
              {t(`finance.einvoice.kind.${k}`, { defaultValue: DEFAULT_LABEL[k] })}
            </option>
          ))}
        </select>
      </WideModalField>
      <WideModalField
        label={t('finance.einvoice.periodLabel', { defaultValue: 'Performance period' })}
      >
        <div className="flex items-center gap-2">
          <input
            type="date"
            value={form.period_start}
            onChange={(e) => onChange({ period_start: e.target.value })}
            className={inputCls}
            aria-label={t('finance.einvoice.periodLabel', { defaultValue: 'Performance period' })}
          />
          <input
            type="date"
            value={form.period_end}
            onChange={(e) => onChange({ period_end: e.target.value })}
            className={inputCls}
            aria-label={t('finance.einvoice.periodLabel', { defaultValue: 'Performance period' })}
          />
        </div>
      </WideModalField>
      {form.einvoice_kind === 'final' && (
        <WideModalField
          span={2}
          label={t('finance.einvoice.deductLabel', { defaultValue: 'Earlier invoices to deduct' })}
        >
          {candidates.length === 0 ? (
            <p className="text-sm text-content-tertiary">
              {t('finance.einvoice.deductNone', { defaultValue: 'No earlier invoices to this customer.' })}
            </p>
          ) : (
            <ul className="space-y-1">
              {candidates.map((c) => (
                <li key={c.number}>
                  <label className="flex items-center gap-2 text-sm">
                    <input type="checkbox" checked={chosen.has(c.number)} onChange={() => toggle(c.number)} />
                    <span className="font-mono">{c.number}</span>
                    <span className="text-content-tertiary">{c.date}</span>
                    <span className="ml-auto font-mono">{c.gross}</span>
                  </label>
                </li>
              ))}
            </ul>
          )}
        </WideModalField>
      )}
    </>
  );
}
