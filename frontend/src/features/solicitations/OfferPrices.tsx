// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * One offer's itemized prices: add, correct, or import a spreadsheet. Every line keeps its source
 * document, page and check state; an empty figure is unknown or not published and is never read as zero.
 */

import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/shared/ui/Button';
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { formatCurrency } from '@/shared/lib/money';
import { useRoleGate } from '@/shared/lib/useRoleGate';
import { Field } from './Field';
import { documentName, useDocuments } from './Documents';
import { solicitationsApi, type Offer, type OfferLine, type OfferLineInput, type PriceSheet, type Solicitation, type Verification } from './api';
import { VERIFICATION, decimalOrNull, label, notAnAmount, toInput } from './labels';

const EMPTY = {
  item_code: '',
  description: '',
  unit: '',
  quantity: '',
  unit_price: '',
  amount: '',
  source_record_id: '',
  source_page: '',
  verification: 'unverified' as Verification,
};
type Form = typeof EMPTY;
/** Notes and lines shown before the rest is only counted. */
const SHOWN = 20;

const formOf = (line: OfferLine): Form => ({
  item_code: line.item_code,
  description: line.description,
  unit: line.unit,
  quantity: toInput(line.quantity),
  unit_price: toInput(line.unit_price),
  amount: toInput(line.amount),
  source_record_id: line.source_record_id ?? '',
  source_page: line.source_page === null ? '' : String(line.source_page),
  verification: line.verification,
});

const toBody = (f: Form): OfferLineInput => ({
  item_code: f.item_code.trim(),
  description: f.description.trim(),
  unit: f.unit.trim(),
  quantity: decimalOrNull(f.quantity),
  unit_price: decimalOrNull(f.unit_price),
  amount: decimalOrNull(f.amount),
  source_record_id: f.source_record_id || null,
  source_page: f.source_page ? Number(f.source_page) : null,
  verification: f.verification,
});

/** Only what was changed, so the server can tell a corrected figure from a confirmed one. */
export function changedFields(before: Form, after: Form): Partial<OfferLineInput> {
  const body = toBody(after);
  return Object.fromEntries(
    (Object.keys(EMPTY) as (keyof Form)[]).filter((k) => before[k] !== after[k]).map((k) => [k, body[k]]),
  );
}

function noteText(t: TFunction, note: PriceSheet['notes'][number]): string {
  const at = { row: `${note.sheet ? `${note.sheet} ` : ''}${note.row ?? ''}`, text: note.text };
  switch (note.code) {
    case 'not_a_number':
      return t('solicitations.note_not_a_number', { ...at, defaultValue: 'Row {{row}}: "{{text}}" is not a number, the field stays empty.' });
    case 'negative':
      return t('solicitations.note_negative', { ...at, defaultValue: 'Row {{row}}: the negative value {{text}} was left out.' });
    case 'too_long':
      return t('solicitations.note_too_long', { ...at, defaultValue: 'Row {{row}}: a long text was shortened.' });
    case 'summary_row':
      return t('solicitations.note_summary_row', { ...at, defaultValue: 'Row {{row}}: the total line "{{text}}" was left out.' });
    default:
      return t('solicitations.note_column_missing', { defaultValue: 'No price column was found, so all prices stay empty.' });
  }
}

export function OfferPrices({ row, offer }: { row: Solicitation; offer: Offer }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const file = useRef<HTMLInputElement>(null);
  const [editing, setEditing] = useState<OfferLine | null>(null);
  const [form, setForm] = useState<Form>(EMPTY);
  const [sheet, setSheet] = useState<{ file: File; preview: PriceSheet } | null>(null);
  const lines = useQuery({
    queryKey: ['solicitations', 'offer-lines', offer.id],
    queryFn: () => solicitationsApi.offerLines(offer.id),
  });
  const documents = useDocuments(row.id);
  const sources = (documents.data?.items ?? []).filter((d) => d.offer_id === null || d.offer_id === offer.id);
  const sourceOf = (id: string | null) => sources.find((d) => d.id === id);

  const done = () => {
    setEditing(null);
    setForm(EMPTY);
    void qc.invalidateQueries({ queryKey: ['solicitations'] });
  };
  const save = useMutation({
    mutationFn: (): Promise<unknown> =>
      editing
        ? solicitationsApi.updateOfferLine(editing.id, changedFields(formOf(editing), form))
        : solicitationsApi.addOfferLine(offer.id, toBody(form)),
    onSuccess: done,
  });
  const remove = useMutation({ mutationFn: solicitationsApi.deleteOfferLine, onSuccess: done });
  const preview = useMutation({
    mutationFn: async (picked: File) => ({ file: picked, preview: await solicitationsApi.importOfferLines(offer.id, picked, false) }),
    onSuccess: setSheet,
  });
  const apply = useMutation({
    mutationFn: (picked: File) => solicitationsApi.importOfferLines(offer.id, picked, true),
    onSuccess: () => {
      setSheet(null);
      done();
    },
  });
  const edit = useRoleGate('editor'); // solicitations.create, solicitations.update
  const deleting = useRoleGate('manager'); // solicitations.delete
  const { confirm, ...confirmProps } = useConfirm();

  const text = {
    title: t('solicitations.prices', { defaultValue: 'Itemized prices' }),
    code: t('common.item', { defaultValue: 'Item' }),
    description: t('boq.description', { defaultValue: 'Description' }),
    unit: t('boq.unit', { defaultValue: 'Unit' }),
    quantity: t('boq.quantity', { defaultValue: 'Quantity' }),
    price: t('bid_management.unit_price', { defaultValue: 'Unit price' }),
    amount: t('solicitations.amount', { defaultValue: 'Amount' }),
    source: t('boq.source_doc_label', { defaultValue: 'Source document' }),
    page: t('markups.page', { defaultValue: 'Page' }),
    unknown: t('solicitations.unknown', { defaultValue: 'Unknown' }),
  };
  const money = (value: string | null, currency: string) => (value === null ? text.unknown : formatCurrency(value, currency));
  const pageOk = form.source_page === '' || /^[1-9]\d*$/.test(form.source_page);
  const ready =
    !!(form.description.trim() || form.item_code.trim()) &&
    pageOk &&
    ![form.quantity, form.unit_price, form.amount].some(notAnAmount);
  const set = (patch: Partial<Form>) => setForm((f) => ({ ...f, ...patch }));
  const items = lines.data?.items ?? [];

  return (
    <section className="space-y-2" aria-label={text.title} data-testid={`prices-${offer.id}`}>
      <h4 className="text-sm font-semibold">{text.title}</h4>
      {items.length > 0 && (
        <div className="max-h-96 overflow-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-start text-xs text-content-tertiary">
                {[text.code, text.description, text.quantity, text.unit, text.price, text.amount, text.source].map((h) => (
                  <th key={h} className="px-1 text-start">
                    {h}
                  </th>
                ))}
                <th />
              </tr>
            </thead>
            <tbody>
              {items.map((line) => {
                const source = sourceOf(line.source_record_id);
                return (
                  <tr key={line.id} data-testid={`price-line-${line.id}`}>
                    <td className="px-1">{line.item_code}</td>
                    <td className="px-1">{line.description}</td>
                    <td className="px-1 tabular-nums">{line.quantity === null ? text.unknown : toInput(line.quantity)}</td>
                    <td className="px-1">{line.unit}</td>
                    <td className="px-1 tabular-nums">{money(line.unit_price, line.currency)}</td>
                    <td className="px-1 tabular-nums">{money(line.amount, line.currency)}</td>
                    <td className="px-1 text-xs">
                      {source && <span className="break-all">{documentName(source)}</span>}
                      {line.source_page !== null && ` ${text.page} ${line.source_page}`}
                      <span className="block text-content-tertiary">{label(t, VERIFICATION, line.verification)}</span>
                    </td>
                    <td className="whitespace-nowrap px-1">
                      <Button
                        variant="ghost"
                        size="sm"
                        disabledReason={edit.reason}
                        onClick={() => {
                          setEditing(line);
                          setForm(formOf(line));
                        }}
                      >
                        {t('common.edit', { defaultValue: 'Edit' })}
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        disabledReason={deleting.reason}
                        disabled={remove.isPending}
                        onClick={() =>
                          void confirm({
                            title: text.title,
                            message: `${line.item_code} ${line.description}`.trim(),
                            confirmLabel: t('common.delete', { defaultValue: 'Delete' }),
                          }).then((ok) => ok && remove.mutate(line.id))
                        }
                      >
                        {t('common.delete', { defaultValue: 'Delete' })}
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (ready && !edit.reason && !save.isPending) save.mutate();
        }}
      >
        <Field text={text.code} value={form.item_code} onChange={(item_code) => set({ item_code })} />
        <Field text={text.description} value={form.description} onChange={(description) => set({ description })} />
        <Field text={text.quantity} type="amount" value={form.quantity} onChange={(quantity) => set({ quantity })} />
        <Field text={text.unit} value={form.unit} onChange={(unit) => set({ unit })} />
        <Field text={text.price} type="amount" value={form.unit_price} onChange={(unit_price) => set({ unit_price })} />
        <Field text={text.amount} type="amount" value={form.amount} onChange={(amount) => set({ amount })} />
        <label className="text-sm">
          {text.source}
          <select className="oe-select block w-48" value={form.source_record_id} onChange={(e) => set({ source_record_id: e.target.value })}>
            <option value="">-</option>
            {sources.map((d) => (
              <option key={d.id} value={d.id}>
                {documentName(d)}
              </option>
            ))}
          </select>
        </label>
        <Field text={text.page} type="number" value={form.source_page} onChange={(source_page) => set({ source_page })} />
        <label className="text-sm">
          {t('common.status', { defaultValue: 'Status' })}
          <select className="oe-select block" value={form.verification} onChange={(e) => set({ verification: e.target.value as Verification })}>
            {Object.keys(VERIFICATION).map((k) => (
              <option key={k} value={k}>
                {label(t, VERIFICATION, k)}
              </option>
            ))}
          </select>
        </label>
        <Button type="submit" disabledReason={edit.reason} disabled={!ready} loading={save.isPending}>
          {editing ? t('solicitations.save', { defaultValue: 'Save' }) : t('solicitations.add_line', { defaultValue: 'Add line' })}
        </Button>
        {editing && (
          <Button variant="ghost" onClick={done}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
        )}
        <input
          ref={file}
          type="file"
          hidden
          accept=".xlsx,.xls,.csv"
          aria-label={t('solicitations.import_prices', { defaultValue: 'Import price sheet' })}
          onChange={(e) => {
            const picked = e.target.files?.[0];
            e.target.value = '';
            if (picked) preview.mutate(picked);
          }}
        />
        <Button variant="secondary" disabledReason={edit.reason} loading={preview.isPending} onClick={() => file.current?.click()}>
          {t('solicitations.import_prices', { defaultValue: 'Import price sheet' })}
        </Button>
      </form>
      <p className="text-xs text-content-tertiary">
        {t('solicitations.empty_means', { defaultValue: 'An empty figure means unknown or not published. It is never read as zero.' })}
      </p>

      {sheet && (
        <div className="space-y-2 rounded-lg border border-border p-3 text-sm" data-testid="price-sheet-preview">
          <p>
            {t('solicitations.import_note', {
              lines: sheet.preview.lines.length,
              existing: sheet.preview.existing,
              defaultValue:
                'Lines found: {{lines}}. Already in this offer: {{existing}}. The file is kept as the source and the new lines start as not verified.',
            })}
          </p>
          <ul className="max-h-60 overflow-auto">
            {sheet.preview.lines.slice(0, SHOWN).map((l, i) => (
              <li key={i}>
                {l.item_code} {l.description}: {l.quantity === null ? text.unknown : toInput(l.quantity)} {l.unit},{' '}
                {money(l.unit_price, offer.currency)}, {money(l.amount, offer.currency)}
              </li>
            ))}
            {sheet.preview.lines.length > SHOWN && <li>+{sheet.preview.lines.length - SHOWN}</li>}
          </ul>
          {sheet.preview.notes.length > 0 && (
            <ul className="max-h-40 overflow-auto text-semantic-warning">
              {sheet.preview.notes.map((n, i) => (
                <li key={i}>{noteText(t, n)}</li>
              ))}
            </ul>
          )}
          <div className="flex gap-2">
            <Button disabled={sheet.preview.lines.length === 0} loading={apply.isPending} onClick={() => apply.mutate(sheet.file)}>
              {t('common.import', { defaultValue: 'Import' })}
            </Button>
            <Button variant="ghost" onClick={() => setSheet(null)}>
              {t('common.cancel', { defaultValue: 'Cancel' })}
            </Button>
          </div>
        </div>
      )}
      <ConfirmDialog {...confirmProps} />
    </section>
  );
}
