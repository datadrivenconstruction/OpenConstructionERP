// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { Fragment, useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Plus, X } from 'lucide-react';
import { Badge } from '@/shared/ui/Badge';
import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';
import { SearchableSelect, type SearchableSelectOption } from '@/shared/ui/SearchableSelect';
import type { SalesTax } from '@/shared/lib/salesTaxes';
import { COST_TYPES, costTypeLabel } from './costTypes';
import {
  editLine,
  invoiceTotals,
  lineNet,
  namedTaxTotals,
  newEditorLine,
  type InvoiceEditorLine,
} from './invoiceLines';

const cellInput =
  'oe-input w-full tabular-nums';

/**
 * The lines of an invoice with a VAT rate each, and the Net / VAT / Gross
 * they add up to.
 *
 * The VAT field offers the project country's rates and stays free to type:
 * a supplier may bill a rate the list does not carry, and 0 is a real rate
 * (exempt or reverse-charged work), distinct from an empty field, which asks
 * the server for the country default.
 */
export function InvoiceLinesEditor({
  lines,
  onChange,
  currency,
  vatOptions,
  defaultVat,
  error,
  contractLineOptions,
  poLineOptions,
  salesTaxes = [],
  accountOptions,
}: {
  lines: InvoiceEditorLine[];
  onChange: (lines: InvoiceEditorLine[]) => void;
  currency?: string;
  vatOptions: string[];
  defaultVat: string | null;
  error?: string;
  /** Given for a supplier invoice: each line can name the contract line it bills. */
  contractLineOptions?: SearchableSelectOption[];
  /** Given when the invoice bills a purchase order: each line can name the order line it bills. */
  poLineOptions?: SearchableSelectOption[];
  /** Two or more named taxes on the subtotal; the lines then carry no VAT rate. */
  salesTaxes?: SalesTax[];
  /** Given for a supplier invoice: the expense accounts a line can be booked to. */
  accountOptions?: SearchableSelectOption[];
}) {
  const { t } = useTranslation();
  const listId = useId();
  const named = salesTaxes.length > 1 ? namedTaxTotals(lines, salesTaxes, currency ?? '') : null;
  const totals = named ?? invoiceTotals(lines);

  const update = (key: string, field: Parameters<typeof editLine>[1], value: string) =>
    onChange(lines.map((line) => (line.key === key ? editLine(line, field, value) : line)));

  const labels = {
    description: t('finance.line_description', { defaultValue: 'Description' }),
    quantity: t('finance.line_quantity', { defaultValue: 'Quantity' }),
    unit: t('finance.line_unit', { defaultValue: 'Unit' }),
    rate: t('finance.line_unit_rate', { defaultValue: 'Unit rate' }),
    vat: t('finance.line_vat_rate', { defaultValue: 'VAT %' }),
    net: t('finance.line_net', { defaultValue: 'Net' }),
    contractLine: t('finance.line_contract_line', { defaultValue: 'Contract line' }),
    noContractLine: t('finance.line_no_contract_line', { defaultValue: 'No contract line' }),
  };
  const setPoLine = (key: string, value: string) =>
    onChange(
      lines.map((line) => {
        if (line.key !== key) return line;
        const picked = poLineOptions?.find((o) => o.value === value);
        // An empty description takes the order line's, so the line reads as the order does.
        const description = line.description.trim() || !picked ? line.description : String(picked.label);
        return { ...line, po_line_id: value, description };
      }),
    );
  const setCoding = (key: string, part: Pick<InvoiceEditorLine, 'ledger_account_code' | 'cost_type'>) =>
    onChange(lines.map((line) => (line.key === key ? { ...line, ...part } : line)));
  const setContractLine = (key: string, value: string) =>
    onChange(lines.map((line) => (line.key === key ? { ...line, contract_line_id: value } : line)));

  return (
    <div className="space-y-3" data-testid="invoice-lines-editor">
      <datalist id={listId}>
        {vatOptions.map((rate) => (
          <option key={rate} value={rate} />
        ))}
      </datalist>
      <div className="overflow-x-auto">
        <table className="oe-table oe-table-compact min-w-[640px]">
          <thead>
            <tr>
              <th className="pb-1">{labels.description}</th>
              <th className="w-20 pb-1">{labels.quantity}</th>
              <th className="w-20 pb-1">{labels.unit}</th>
              <th className="w-28 pb-1">{labels.rate}</th>
              {!named && <th className="w-24 pb-1">{labels.vat}</th>}
              <th className="w-28 pb-1 text-right">{labels.net}</th>
              <th className="w-8 pb-1" />
            </tr>
          </thead>
          <tbody>
            {lines.map((line, index) => (
              <tr key={line.key} className="align-top" data-testid="invoice-line">
                <td>
                  <input
                    className={cellInput}
                    value={line.description}
                    aria-label={labels.description}
                    onChange={(e) => update(line.key, 'description', e.target.value)}
                  />
                  {contractLineOptions && contractLineOptions.length > 0 && (
                    <div className="mt-1">
                      <SearchableSelect
                        value={line.contract_line_id ?? ''}
                        onChange={(v) => setContractLine(line.key, v)}
                        options={contractLineOptions}
                        allowEmpty
                        emptyLabel={labels.noContractLine}
                        placeholder={labels.contractLine}
                        data-testid="invoice-line-contract-line"
                      />
                    </div>
                  )}
                  {poLineOptions && poLineOptions.length > 0 && (
                    <div className="mt-1">
                      <SearchableSelect
                        value={line.po_line_id ?? ''}
                        onChange={(v) => setPoLine(line.key, v)}
                        options={poLineOptions}
                        allowEmpty
                        emptyLabel={t('finance.line_no_po_line', { defaultValue: 'No order line' })}
                        placeholder={t('finance.line_po_line', { defaultValue: 'Order line' })}
                        data-testid="invoice-line-po-line"
                      />
                    </div>
                  )}
                  {accountOptions && (
                    <div className="mt-1 flex flex-wrap items-center gap-1">
                      <div className="min-w-[12rem] flex-1">
                        <SearchableSelect
                          value={line.ledger_account_code ?? ''}
                          onChange={(v) => setCoding(line.key, { ledger_account_code: v })}
                          options={accountOptions}
                          allowEmpty
                          emptyLabel={t('finance.line_no_account', { defaultValue: 'No ledger account' })}
                          placeholder={t('finance.line_ledger_account', { defaultValue: 'Ledger account' })}
                          data-testid="invoice-line-account"
                        />
                      </div>
                      <select
                        className="oe-input oe-select w-36"
                        value={line.cost_type ?? ''}
                        aria-label={t('finance.line_cost_type', { defaultValue: 'Cost type' })}
                        onChange={(e) => setCoding(line.key, { cost_type: e.target.value })}
                      >
                        <option value="">{t('finance.line_no_cost_type', { defaultValue: 'Not set' })}</option>
                        {COST_TYPES.map((type) => (
                          <option key={type} value={type}>
                            {costTypeLabel(t, type)}
                          </option>
                        ))}
                      </select>
                      {!line.ledger_account_code && (
                        <Badge variant="warning" size="sm">
                          {t('finance.line_no_account', { defaultValue: 'No ledger account' })}
                        </Badge>
                      )}
                    </div>
                  )}
                </td>
                <td>
                  <input
                    type="number"
                    step="any"
                    min="0"
                    className={cellInput}
                    value={line.quantity}
                    aria-label={labels.quantity}
                    onChange={(e) => update(line.key, 'quantity', e.target.value)}
                  />
                </td>
                <td>
                  <input
                    className={cellInput}
                    value={line.unit}
                    aria-label={labels.unit}
                    onChange={(e) => update(line.key, 'unit', e.target.value)}
                  />
                </td>
                <td>
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    className={cellInput}
                    value={line.unit_rate}
                    aria-label={labels.rate}
                    placeholder="0.00"
                    onChange={(e) => update(line.key, 'unit_rate', e.target.value)}
                  />
                </td>
                {!named && (
                  <td>
                    <input
                      type="number"
                      step="any"
                      min="0"
                      list={listId}
                      className={cellInput}
                      value={line.vat_rate}
                      aria-label={labels.vat}
                      placeholder={defaultVat ?? ''}
                      onChange={(e) => update(line.key, 'vat_rate', e.target.value)}
                    />
                  </td>
                )}
                <td className="text-right tabular-nums leading-9">
                  <MoneyDisplay amount={lineNet(line)} currency={currency} />
                </td>
                <td>
                  {lines.length > 1 && (
                    <button
                      type="button"
                      className="flex h-9 w-8 items-center justify-center rounded-lg text-content-tertiary hover:bg-surface-secondary hover:text-semantic-error"
                      aria-label={t('finance.line_remove', { defaultValue: 'Remove line {{n}}', n: index + 1 })}
                      onClick={() => onChange(lines.filter((l) => l.key !== line.key))}
                    >
                      <X size={14} />
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <button
        type="button"
        className="inline-flex items-center gap-1 text-xs font-medium text-oe-blue hover:underline"
        onClick={() => onChange([...lines, newEditorLine(defaultVat)])}
      >
        <Plus size={12} />
        {t('finance.line_add', { defaultValue: 'Add line' })}
      </button>

      {error && <p className="text-xs font-medium text-semantic-error">{error}</p>}

      <dl
        className="ml-auto grid w-full max-w-xs grid-cols-2 gap-x-4 gap-y-1 rounded-lg bg-surface-secondary/60 px-4 py-3 text-sm"
        data-testid="invoice-totals"
      >
        <dt className="text-content-secondary">{t('finance.total_net', { defaultValue: 'Net' })}</dt>
        <dd className="text-right tabular-nums" data-testid="invoice-total-net">
          <MoneyDisplay amount={totals.subtotal} currency={currency} />
        </dd>
        {named ? (
          named.charged.map((tax, i) => (
            <Fragment key={i}>
              <dt className="text-content-secondary">{`${tax.label} ${tax.rate}%`}</dt>
              <dd className="text-right tabular-nums" data-testid="invoice-total-named-tax">
                <MoneyDisplay amount={tax.tax} currency={currency} />
              </dd>
            </Fragment>
          ))
        ) : (
          <>
            <dt className="text-content-secondary">{t('finance.total_vat', { defaultValue: 'VAT' })}</dt>
            <dd className="text-right tabular-nums" data-testid="invoice-total-vat">
              <MoneyDisplay amount={totals.tax} currency={currency} />
            </dd>
          </>
        )}
        <dt className="font-semibold text-content-primary">{t('finance.total_gross', { defaultValue: 'Gross' })}</dt>
        <dd className="text-right font-semibold tabular-nums" data-testid="invoice-total-gross">
          <MoneyDisplay amount={totals.total} currency={currency} />
        </dd>
      </dl>
    </div>
  );
}
