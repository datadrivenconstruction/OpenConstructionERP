/** Settings > Company & documents: the company's own payment schedules, described per document language. */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Plus, Trash2 } from 'lucide-react';
import { SUPPORTED_LANGUAGES } from '@/app/i18n';
import { Button } from '@/shared/ui/Button';
import { Card } from '@/shared/ui/Card';
import { getErrorMessage } from '@/shared/lib/api';
import { documentLocaleName } from '@/shared/lib/documentExport';
import { useToastStore } from '@/stores/useToastStore';
import { useOfferSettings, useSaveOfferSettings } from './api';
import { hasAmounts, nameIn, percentSum, toUnits, wireDecimal, type CompanySchedule, type ScheduleRow } from './schedule';

const DUE_TYPES = ['signing', 'date', 'activity', 'acceptance'] as const;
const inputCls = 'oe-input w-full';

function newRow(percent: string): ScheduleRow {
  return { code: '', name: '', kind: 'progress', percent, value: '0', due: { type: 'signing' }, lag_days: 0, basis: 'percent', names: {} };
}

/** Whether the server would take these templates: unique names, described rows, 100 % each. */
export function schedulesComplete(templates: CompanySchedule[]): boolean {
  const names = templates.map((tpl) => tpl.name.trim().toLowerCase());
  return (
    names.every(Boolean) &&
    new Set(names).size === names.length &&
    templates.every(
      (tpl) =>
        tpl.rows.every((r) => nameIn(r, 'en').trim() !== '') &&
        (hasAmounts(tpl.rows)
          ? /^[A-Z]{3}$/.test(tpl.currency ?? '') &&
            tpl.rows.slice(0, -1).every((r) => toUnits(r.basis === 'value' ? r.value : r.percent) > 0n) &&
            toUnits(percentSum(tpl.rows.slice(0, -1).filter((r) => r.basis !== 'value'))) < toUnits('100')
          : percentSum(tpl.rows) === '100' && tpl.rows.every((r) => toUnits(r.percent) > 0n)),
    )
  );
}

/** Rows as saved: numbered, the first a deposit and the last the final payment, one description as the fallback. */
export function templatesForSave(templates: CompanySchedule[]): CompanySchedule[] {
  return templates.map((tpl) => {
    const amounts = hasAmounts(tpl.rows);
    return {
      name: tpl.name.trim(),
      currency: amounts ? tpl.currency : '',
      rows: tpl.rows.map((r, i) => {
        const last = i === tpl.rows.length - 1;
        const fixed = !last && r.basis === 'value';
        return {
          ...r,
          code: String(i + 1),
          kind: last ? 'final' : i === 0 ? 'deposit' : 'progress',
          percent: fixed || (last && amounts) ? '0' : wireDecimal(r.percent),
          name: nameIn(r, 'en').trim(),
          value: fixed ? wireDecimal(r.value) : '0',
          basis: fixed ? 'value' : 'percent',
        };
      }),
    };
  });
}

export function ScheduleTemplatesCard() {
  const { t, i18n } = useTranslation();
  const q = useOfferSettings();
  const save = useSaveOfferSettings();
  const addToast = useToastStore((s) => s.addToast);
  const [templates, setTemplates] = useState<CompanySchedule[]>([]);
  const [standard, setStandard] = useState<number>(-1);
  const [lang, setLang] = useState(i18n.language || 'en');
  // Keyed by content: saving another card refetches the settings and must not discard what is typed here.
  const stored = q.data ? JSON.stringify([q.data.schedule_templates ?? [], q.data.default_schedule]) : null;
  useEffect(() => {
    if (stored === null) return;
    const [saved, usual] = JSON.parse(stored) as [CompanySchedule[], string | null];
    setTemplates(saved);
    setStandard(saved.findIndex((tpl) => tpl.name === usual));
  }, [stored]);

  const change = (index: number, next: CompanySchedule) => setTemplates(templates.map((tpl, i) => (i === index ? next : tpl)));
  const editRow = (index: number, row: number, patch: Partial<ScheduleRow>) => {
    const tpl = templates[index];
    if (tpl) change(index, { ...tpl, rows: tpl.rows.map((r, i) => (i === row ? { ...r, ...patch } : r)) });
  };
  const describe = (index: number, row: number, current: ScheduleRow, text: string) => {
    // A description typed before translations existed stays as the fallback of the other languages.
    const names = { ...(current.names ?? {}), [lang]: text };
    editRow(index, row, { names, name: current.name || text });
  };
  const complete = schedulesComplete(templates);
  const nameLabel = t('offers.settings.schedule_name', { defaultValue: 'Template name' });
  const rowLabel = t('offers.schedule.instalment', { defaultValue: 'Instalment' });
  const dueLabel = t('offers.schedule.due_when', { defaultValue: 'Due when' });
  const currencyLabel = t('common.currency', { defaultValue: 'Currency' });
  const deleteLabel = t('common.delete', { defaultValue: 'Delete' });

  return (
    <Card padding="md">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold">{t('offers.settings.schedules_title', { defaultValue: 'Payment schedules' })}</h2>
          <p className="text-xs text-content-tertiary">
            {t('offers.settings.schedules_hint', { defaultValue: 'Your own templates for the payment schedule of an offer. Percentages follow the offer total.' })}
          </p>
        </div>
        {templates.length > 0 && (
          <label className="text-xs text-content-secondary">
            {t('offers.settings.schedule_language', { defaultValue: 'Descriptions in' })}
            <select className={`${inputCls} oe-select`} value={lang} onChange={(e) => setLang(e.target.value)}>
              {[...new Set([lang, ...SUPPORTED_LANGUAGES.map((l) => l.code as string)])].map((code) => (
                <option key={code} value={code}>
                  {documentLocaleName(code)}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>

      <div className="space-y-4">
        {templates.map((tpl, i) => {
          const sum = percentSum(tpl.rows);
          const amounts = hasAmounts(tpl.rows);
          return (
            <section key={i} className="rounded-md border border-border-light p-3" data-testid="schedule-template">
              <div className="mb-2 flex flex-wrap items-center gap-3">
                <input className={`${inputCls} max-w-xs`} value={tpl.name} maxLength={40} aria-label={nameLabel} placeholder={nameLabel} onChange={(e) => change(i, { ...tpl, name: e.target.value })} />
                <label className="flex items-center gap-1 text-xs">
                  <input type="checkbox" checked={standard === i} onChange={(e) => setStandard(e.target.checked ? i : -1)} />
                  {t('offers.settings.schedule_default', { defaultValue: 'Use for new offers' })}
                </label>
                <button
                  type="button"
                  className="ml-auto text-xs text-semantic-error underline"
                  onClick={() => {
                    setTemplates(templates.filter((_, n) => n !== i));
                    setStandard(standard === i ? -1 : standard > i ? standard - 1 : standard);
                  }}
                >
                  {deleteLabel}
                </button>
              </div>
              {tpl.rows.map((row, n) => (
                <div key={n} className="mb-2 flex flex-wrap items-center gap-2">
                  <input
                    className={`${inputCls} min-w-40 flex-1`}
                    value={row.names?.[lang] ?? ''}
                    maxLength={200}
                    aria-label={rowLabel}
                    placeholder={nameIn(row, lang) || rowLabel}
                    onChange={(e) => describe(i, n, row, e.target.value)}
                  />
                  <select className={`${inputCls} oe-select w-44`} value={String(row.due.type)} aria-label={dueLabel} onChange={(e) => editRow(i, n, { due: { type: e.target.value } })}>
                    {DUE_TYPES.map((d) => (
                      <option key={d} value={d}>
                        {t(`offers.schedule.due.${d}`, { defaultValue: d })}
                      </option>
                    ))}
                  </select>
                  {amounts && n === tpl.rows.length - 1 ? (
                    <span className="text-xs text-content-tertiary">{t('offers.schedule.takes_rest', { defaultValue: 'Takes the rest' })}</span>
                  ) : (
                    <>
                      <input
                        className={`${inputCls} w-28 text-right tabular-nums`}
                        inputMode="decimal"
                        value={(row.basis === 'value' ? row.value : row.percent) ?? ''}
                        aria-label={row.basis === 'value' ? t('offers.schedule.amount_net', { defaultValue: 'Amount (net)' }) : '%'}
                        onChange={(e) => editRow(i, n, row.basis === 'value' ? { value: e.target.value } : { percent: e.target.value })}
                      />
                      {n < tpl.rows.length - 1 ? (
                        <select
                          className={`${inputCls} oe-select w-20`}
                          value={row.basis === 'value' ? 'value' : 'percent'}
                          aria-label={t('offers.schedule.basis', { defaultValue: 'Percent or amount' })}
                          onChange={(e) => editRow(i, n, { basis: e.target.value as 'percent' | 'value' })}
                        >
                          <option value="percent">%</option>
                          <option value="value">{tpl.currency || '#'}</option>
                        </select>
                      ) : (
                        <span className="text-sm text-content-tertiary" aria-hidden>%</span>
                      )}
                    </>
                  )}
                  {tpl.rows.length > 1 && (
                    <button type="button" className="p-1 text-content-tertiary hover:text-semantic-error" aria-label={deleteLabel} onClick={() => change(i, { ...tpl, rows: tpl.rows.filter((_, k) => k !== n) })}>
                      <Trash2 size={14} />
                    </button>
                  )}
                </div>
              ))}
              <Button size="sm" variant="ghost" icon={<Plus size={14} />} disabled={tpl.rows.length >= 24} onClick={() => change(i, { ...tpl, rows: [...tpl.rows, newRow('')] })}>
                {t('offers.schedule.add', { defaultValue: 'Add instalment' })}
              </Button>
              {amounts && (
                <input
                  className={`${inputCls} ml-2 inline-block w-20 uppercase`}
                  value={tpl.currency ?? ''}
                  maxLength={3}
                  aria-label={currencyLabel}
                  placeholder={currencyLabel}
                  onChange={(e) => change(i, { ...tpl, currency: e.target.value.toUpperCase() })}
                />
              )}
              {!amounts && sum !== '100' && (
                <p className="text-xs text-semantic-error" role="alert">
                  {t('offers.settings.schedule_sum', { sum, defaultValue: 'The percentages add up to {{sum}}%, not 100%.' })}
                </p>
              )}
            </section>
          );
        })}
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button size="sm" variant="secondary" icon={<Plus size={14} />} disabled={!q.data} onClick={() => setTemplates([...templates, { name: '', rows: [newRow('50'), { ...newRow('50'), due: { type: 'acceptance' } }] }])}>
          {t('offers.settings.schedule_add', { defaultValue: 'New template' })}
        </Button>
        <Button
          size="sm"
          disabled={!q.data || !complete || save.isPending}
          onClick={() => {
            const rows = templatesForSave(templates);
            save.mutate(
              { schedule_templates: rows, default_schedule: rows[standard]?.name ?? '' },
              { onError: (e) => addToast({ type: 'error', title: t('offers.settings.schedules_title', { defaultValue: 'Payment schedules' }), message: getErrorMessage(e) }) },
            );
          }}
        >
          {t('common.save', { defaultValue: 'Save' })}
        </Button>
        {!complete && (
          <span className="text-xs text-content-tertiary">
            {t('offers.settings.schedule_incomplete', { defaultValue: 'Each template needs its own name, and every instalment a description and a percentage.' })}
          </span>
        )}
      </div>
    </Card>
  );
}
