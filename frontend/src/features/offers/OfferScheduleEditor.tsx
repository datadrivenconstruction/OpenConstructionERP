/** Inline payment schedule of an offer: instalment rows shaped like contract milestones. */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Plus, Trash2 } from 'lucide-react';
import { Button } from '@/shared/ui/Button';
import { formatCurrency } from '@/shared/lib/money';
import { instalmentNames } from './instalmentNames';
import { minorDigits, rowsFromCompany, rowsFromTemplate, scheduleBar, syncRows, takeTheRest, templateFromRows, type CompanySchedule, type ScheduleRow } from './schedule';

interface Props {
  rows: ScheduleRow[];
  /** Net total of the offer as a decimal string. */
  net: string;
  currency: string;
  readOnly?: boolean;
  /** Language of the printed offer; template rows are named in it. */
  documentLocale?: string;
  /** The company's own payment schedules, listed before the standard splits. */
  templates?: CompanySchedule[];
  onChange: (rows: ScheduleRow[]) => void;
  /** Keeps the schedule as a company template; resolves to false when that failed. */
  onSaveTemplate?: (template: CompanySchedule) => Promise<boolean>;
  /** The template new offers of this project start with, and how to choose it. */
  projectDefault?: string;
  onProjectDefault?: (name: string) => void;
}

const DUE_TYPES = ['signing', 'date', 'activity', 'acceptance'] as const;
const inputCls =
  'oe-input w-full tabular-nums';

export function OfferScheduleEditor({
  rows: saved,
  net,
  currency,
  readOnly = false,
  documentLocale,
  templates: all = [],
  onChange,
  onSaveTemplate,
  projectDefault = '',
  onProjectDefault,
}: Props) {
  const { t, i18n } = useTranslation();
  // What is typed stays here until the field is left: saving every keystroke let a slow answer undo the next ones.
  const [typed, setTyped] = useState<ScheduleRow[] | null>(null);
  const [templateName, setTemplateName] = useState<string | null>(null);
  const [unsaved, setUnsaved] = useState(saved);
  const content = JSON.stringify(saved);
  useEffect(() => setUnsaved(JSON.parse(content) as ScheduleRow[]), [content]);
  const rows = typed ?? unsaved;
  // Fixed amounts mean nothing in another currency.
  const templates = all.filter((tpl) => !tpl.currency || tpl.currency === currency);
  const places = minorDigits(currency);
  const bar = scheduleBar(rows, net, currency);

  const save = (next: ScheduleRow[]) => {
    setTyped(null);
    setUnsaved(next);
    onChange(next);
  };
  const patched = (index: number, patch: Partial<ScheduleRow>) => rows.map((r, i) => (i === index ? { ...r, ...patch } : r));
  const type = (index: number, patch: Partial<ScheduleRow>) => setTyped(patched(index, patch));
  const edit = (index: number, patch: Partial<ScheduleRow>) => save(patched(index, patch));
  const leave = (index: number, field?: 'percent' | 'value') => {
    if (typed) save(field ? syncRows(typed, net, currency, { index, field }) : typed);
  };
  const setBasis = (index: number, field: 'percent' | 'value') => save(syncRows(rows, net, currency, { index, field }));
  const addRow = () => {
    const kind = rows.length === 0 ? 'deposit' : 'progress';
    const added: ScheduleRow = { code: String(rows.length + 1), name: '', kind, percent: '0', value: '0', due: { type: 'signing' }, lag_days: 0 };
    const demoted = rows.map((r, idx) => (idx === rows.length - 1 ? { ...r, kind: 'progress' as const } : r));
    save(takeTheRest([...demoted, { ...added, kind: 'final' as const }], net, places));
  };
  const removeRow = (index: number) => save(takeTheRest(rows.filter((_, i) => i !== index), net, places));
  const useTemplate = async (key: string) => {
    const locale = documentLocale ?? i18n.language;
    const own = templates.find((tpl) => `own:${tpl.name}` === key);
    if (own) {
      save(rowsFromCompany(own, net, currency, locale));
      return;
    }
    const names = await instalmentNames(locale);
    save(rowsFromTemplate(key, net, currency).map((r) => ({ ...r, name: names[r.kind] ?? r.name })));
  };
  const templateSelect = (
    <select
      className={`${inputCls} oe-select w-auto`}
      value=""
      aria-label={t('offers.schedule.template', { defaultValue: 'Template' })}
      onChange={(e) => e.target.value && void useTemplate(e.target.value)}
    >
      <option value="">{t('offers.schedule.template', { defaultValue: 'Template' })}</option>
      {templates.map((tpl) => (
        <option key={tpl.name} value={`own:${tpl.name}`}>
          {tpl.name}
        </option>
      ))}
      <option value="30_40_30">30 / 40 / 30</option>
      <option value="50_50">50 / 50</option>
      <option value="completion">{t('offers.schedule.completion', { defaultValue: '100% on completion' })}</option>
    </select>
  );
  const fillRest = () => save(takeTheRest(rows, net, places));

  const basisLabel = t('offers.schedule.basis', { defaultValue: 'Percent or amount' });
  const nameLabel = t('offers.settings.schedule_name', { defaultValue: 'Template name' });
  const nameFree = !!templateName?.trim() && !all.some((tpl) => tpl.name.trim().toLowerCase() === templateName.trim().toLowerCase());
  const projectSelect = !readOnly && onProjectDefault && all.length > 0 && (
    <label className="flex flex-wrap items-center gap-2 text-xs text-content-secondary">
      {t('offers.schedule.project_default', { defaultValue: 'New offers of this project start with' })}
      <select className={`${inputCls} oe-select w-auto`} value={projectDefault} onChange={(e) => onProjectDefault(e.target.value)}>
        <option value="">-</option>
        {all.map((tpl) => (
          <option key={tpl.name} value={tpl.name}>
            {tpl.name}
          </option>
        ))}
      </select>
    </label>
  );

  if (rows.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-border-light p-4 text-sm text-content-secondary">
        <p>{t('offers.schedule.empty', { defaultValue: 'No payment schedule. The customer pays the total on the invoice terms.' })}</p>
        {!readOnly && (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Button variant="secondary" size="sm" onClick={() => useTemplate('30_40_30')}>
              {t('offers.schedule.use_30_40_30', { defaultValue: 'Use 30 / 40 / 30' })}
            </Button>
            {templates.length > 0 && templateSelect}
            {projectSelect}
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <table className="oe-table oe-table-compact">
        <thead>
          <tr>
            <th className="w-8">#</th>
            <th>{t('offers.schedule.instalment', { defaultValue: 'Instalment' })}</th>
            <th>{t('offers.schedule.due_when', { defaultValue: 'Due when' })}</th>
            <th className="w-20" aria-label={basisLabel} />
            <th className="w-24 text-right">%</th>
            <th className="w-36 text-right">{t('offers.schedule.amount_net', { defaultValue: 'Amount (net)' })}</th>
            <th className="w-8" />
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => {
            const last = i === rows.length - 1;
            const fixed = !last && row.basis === 'value';
            return (
              <tr key={i} className="align-top">
                <td className="text-content-tertiary">{i + 1}</td>
                <td>
                  <input
                    className={inputCls}
                    value={row.name}
                    disabled={readOnly}
                    aria-label={t('offers.schedule.instalment', { defaultValue: 'Instalment' })}
                    onChange={(e) => type(i, { name: e.target.value, names: null })}
                    onBlur={() => leave(i)}
                  />
                </td>
                <td>
                  <select
                    className={`${inputCls} oe-select`}
                    value={String(row.due.type)}
                    disabled={readOnly}
                    aria-label={t('offers.schedule.due_when', { defaultValue: 'Due when' })}
                    onChange={(e) => edit(i, { due: { ...row.due, type: e.target.value } })}
                  >
                    {DUE_TYPES.map((d) => (
                      <option key={d} value={d}>
                        {t(`offers.schedule.due.${d}`, { defaultValue: d })}
                      </option>
                    ))}
                  </select>
                </td>
                <td>
                  {!last && (
                    <select
                      className={`${inputCls} oe-select`}
                      value={fixed ? 'value' : 'percent'}
                      disabled={readOnly}
                      aria-label={basisLabel}
                      onChange={(e) => setBasis(i, e.target.value as 'percent' | 'value')}
                    >
                      <option value="percent">%</option>
                      <option value="value">{currency}</option>
                    </select>
                  )}
                </td>
                <td>
                  <input
                    className={`${inputCls} text-right`}
                    inputMode="decimal"
                    value={row.percent ?? ''}
                    disabled={readOnly || last || fixed}
                    aria-label="%"
                    onChange={(e) => type(i, { percent: e.target.value })}
                    onBlur={() => leave(i, 'percent')}
                  />
                </td>
                <td>
                  <input
                    className={`${inputCls} text-right`}
                    inputMode="decimal"
                    value={row.value ?? ''}
                    disabled={readOnly || last || !fixed}
                    aria-label={t('offers.schedule.amount_net', { defaultValue: 'Amount (net)' })}
                    onChange={(e) => type(i, { value: e.target.value })}
                    onBlur={() => leave(i, 'value')}
                  />
                  {last && (
                    <span className="text-xs text-content-tertiary">{t('offers.schedule.takes_rest', { defaultValue: 'Takes the rest' })}</span>
                  )}
                </td>
                <td>
                  {!readOnly && rows.length > 1 && (
                    <button type="button" className="p-1 text-content-tertiary hover:text-semantic-error" onClick={() => removeRow(i)} aria-label={t('common.delete', { defaultValue: 'Delete' })}>
                      <Trash2 size={14} />
                    </button>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      <div className="flex flex-wrap items-center justify-between gap-2">
        {!readOnly && (
          <div className="flex gap-2">
            <Button variant="ghost" size="sm" icon={<Plus size={14} />} onClick={addRow}>
              {t('offers.schedule.add', { defaultValue: 'Add instalment' })}
            </Button>
            {templateSelect}
            {onSaveTemplate && templateName === null && (
              <Button variant="ghost" size="sm" onClick={() => setTemplateName('')}>
                {t('offers.schedule.save_template', { defaultValue: 'Save as template' })}
              </Button>
            )}
          </div>
        )}
        <div
          role="status"
          aria-live="polite"
          data-state={bar.state}
          className={
            bar.state === 'ok'
              ? 'rounded-md bg-semantic-success-bg px-3 py-1 text-sm text-semantic-success'
              : bar.state === 'left'
                ? 'rounded-md bg-semantic-warning-bg px-3 py-1 text-sm text-semantic-warning'
                : 'rounded-md bg-semantic-error-bg px-3 py-1 text-sm text-semantic-error'
          }
        >
          {bar.state === 'ok' && t('offers.schedule.ok', { defaultValue: '100% scheduled' })}
          {bar.state === 'left' &&
            t('offers.schedule.left', { percent: `${bar.percent}%`, amount: formatCurrency(Number(bar.amount), currency), defaultValue: '{{percent}} scheduled, {{amount}} left' })}
          {bar.state === 'over' &&
            t('offers.schedule.over', { percent: `${bar.percent}%`, amount: formatCurrency(Number(bar.amount), currency), defaultValue: '{{percent}}, {{amount}} over the net' })}
          {!readOnly && bar.state !== 'ok' && (
            <button type="button" className="ml-3 underline" onClick={fillRest}>
              {t('offers.schedule.fill_rest', { defaultValue: 'Put the rest on the last instalment' })}
            </button>
          )}
        </div>
      </div>
      {!readOnly && onSaveTemplate && templateName !== null && (
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (nameFree) void onSaveTemplate(templateFromRows(templateName, rows, currency)).then((ok) => ok && setTemplateName(null));
          }}
        >
          <input className={`${inputCls} max-w-xs`} value={templateName} maxLength={40} aria-label={nameLabel} placeholder={nameLabel} onChange={(e) => setTemplateName(e.target.value)} />
          <Button type="submit" size="sm" disabled={!nameFree || bar.state !== 'ok'}>
            {t('common.save', { defaultValue: 'Save' })}
          </Button>
          <Button type="button" variant="ghost" size="sm" onClick={() => setTemplateName(null)}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
        </form>
      )}
      {projectSelect}
    </div>
  );
}
