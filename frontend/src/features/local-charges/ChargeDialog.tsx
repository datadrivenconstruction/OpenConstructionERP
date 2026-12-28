// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Plus, X } from 'lucide-react';
import { Button, CountryCombobox, WideModal, WideModalField, WideModalSection } from '@/shared/ui';
import { CurrencyPicker } from '@/shared/ui/CurrencyPicker';
import { getErrorMessage } from '@/shared/lib/api';
import { BASES, METHODS, localChargesApi, type BaseCode, type Method, type Place, type Rule } from './api';
import { baseLabel, methodLabel } from './labels';
import { emptyForm, formFromRule, hasBrackets, toContent, type RuleForm } from './logic';
import { fmtList } from '@/shared/lib/formatters';

interface ChargeDialogProps {
  /** The version being changed; without it the dialog enters a new charge. */
  rule: Rule | null;
  place: Place;
  currency: string;
  onClose: () => void;
  onSaved: () => void;
}

/** Enter a charge, or store a change as its next version. Nothing here overwrites a stored rule. */
export function ChargeDialog({ rule, place, currency, onClose, onSaved }: ChargeDialogProps) {
  const { t } = useTranslation();
  const [where, setWhere] = useState<Place>(place);
  const [name, setName] = useState('');
  const [form, setForm] = useState<RuleForm>(() => (rule ? formFromRule(rule) : emptyForm(currency)));
  const [checked, setChecked] = useState(false);
  const set = (patch: Partial<RuleForm>) => setForm((f) => ({ ...f, ...patch }));

  const namesQ = useQuery({
    queryKey: ['local-charges', 'names', where.country],
    queryFn: () => localChargesApi.names(where.country),
    enabled: !rule && where.country.length === 2,
  });
  const known = namesQ.data?.names ?? [];
  const { content, invalid } = toContent(form);
  const placeOk = !!rule || (where.country.length === 2 && name.trim() !== '');
  const bad = (field: string) => (checked && invalid.has(field) ? t('local_charges.check_input', { defaultValue: 'Check the numbers and dates.' }) : undefined);

  const saveM = useMutation({
    mutationFn: () =>
      rule
        ? localChargesApi.addVersion(rule.id, content)
        : localChargesApi.create({
            ...where,
            charge_name: name.trim(),
            charge_code: known.find((k) => k.name === name.trim())?.code ?? '',
            ...content,
          }),
    onSuccess: onSaved,
  });
  const submit = () => {
    setChecked(true);
    if (placeOk && invalid.size === 0) saveM.mutate();
  };
  const pickName = (value: string) => {
    setName(value);
    const base = known.find((k) => k.name === value)?.base;
    if (base) set({ base });
  };
  const setBracket = (index: number, patch: Partial<RuleForm['brackets'][number]>) =>
    set({ brackets: form.brackets.map((b, i) => (i === index ? { ...b, ...patch } : b)) });
  const last = form.brackets.length - 1;

  return (
    <WideModal
      open
      onClose={onClose}
      busy={saveM.isPending}
      title={rule ? t('local_charges.new_version', { defaultValue: 'New version' }) : t('local_charges.add', { defaultValue: 'Add charge' })}
      subtitle={rule ? t('local_charges.new_version_hint', { defaultValue: 'The current version stays in the history and in saved calculations. The new one replaces it from its first day, once it is reviewed.' }) : undefined}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t('common.cancel', { defaultValue: 'Cancel' })}</Button>
          <Button variant="primary" disabled={saveM.isPending} onClick={submit}>{t('common.save', { defaultValue: 'Save' })}</Button>
        </>
      }
    >
      {rule ? (
        <p className="mb-4 text-sm font-medium text-content-primary">
          {rule.charge_name} <span className="font-normal text-content-secondary">{fmtList([rule.municipality, rule.region, rule.country].filter(Boolean))}</span>
        </p>
      ) : (
        <WideModalSection columns={3}>
          <WideModalField label={t('local_charges.country', { defaultValue: 'Country' })} required htmlFor="lc-country">
            <CountryCombobox id="lc-country" value={where.country} onChange={(country) => setWhere((w) => ({ ...w, country }))} />
          </WideModalField>
          <WideModalField label={t('local_charges.region', { defaultValue: 'Region' })}>
            <input className="oe-input" maxLength={120} value={where.region} onChange={(e) => setWhere((w) => ({ ...w, region: e.target.value }))} />
          </WideModalField>
          <WideModalField label={t('local_charges.municipality', { defaultValue: 'Municipality' })} hint={t('local_charges.municipality_hint', { defaultValue: 'Leave empty if the charge applies to the whole region or country.' })}>
            <input className="oe-input" maxLength={160} value={where.municipality} onChange={(e) => setWhere((w) => ({ ...w, municipality: e.target.value }))} />
          </WideModalField>
          <WideModalField label={t('local_charges.charge', { defaultValue: 'Charge' })} required span={3} htmlFor="lc-name">
            <input id="lc-name" className="oe-input" list="lc-names" maxLength={200} value={name} onChange={(e) => pickName(e.target.value)} />
            <datalist id="lc-names">{known.map((k) => <option key={k.code} value={k.name} />)}</datalist>
          </WideModalField>
        </WideModalSection>
      )}

      <WideModalSection columns={3}>
        <WideModalField label={t('local_charges.base', { defaultValue: 'Charged on' })} htmlFor="lc-base">
          <select id="lc-base" className="oe-select" value={form.base} onChange={(e) => set({ base: e.target.value as BaseCode })}>
            {BASES.map((b) => <option key={b} value={b}>{baseLabel(t, b)}</option>)}
          </select>
        </WideModalField>
        <WideModalField label={t('local_charges.method', { defaultValue: 'Calculation' })} span={2} htmlFor="lc-method">
          <select id="lc-method" className="oe-select" value={form.method} onChange={(e) => set({ method: e.target.value as Method | '' })}>
            <option value="">{methodLabel(t, null)}</option>
            {METHODS.map((m) => <option key={m} value={m}>{methodLabel(t, m)}</option>)}
          </select>
        </WideModalField>
        <WideModalField label={t('common.currency', { defaultValue: 'Currency' })} required error={bad('currency')} htmlFor="lc-currency">
          <CurrencyPicker id="lc-currency" value={form.currency} onChange={(code) => set({ currency: code })} />
        </WideModalField>
        {form.method === 'flat' && (
          <WideModalField label={t('local_charges.rate_pct', { defaultValue: 'Rate, %' })} error={bad('rate_pct')}>
            <input className="oe-input tabular-nums" inputMode="decimal" value={form.rate_pct} onChange={(e) => set({ rate_pct: e.target.value })} />
          </WideModalField>
        )}
        {form.method === 'fixed' && (
          <WideModalField label={t('local_charges.method_fixed', { defaultValue: 'Fixed amount' })} error={bad('fixed_amount')}>
            <input className="oe-input tabular-nums" inputMode="decimal" value={form.fixed_amount} onChange={(e) => set({ fixed_amount: e.target.value })} />
          </WideModalField>
        )}
      </WideModalSection>
      <p className="mb-4 text-xs text-content-secondary">
        {t('local_charges.conditions_hint', { defaultValue: 'One rule cannot yet hold different rates for different kinds of work, for example a lower rate for public works. The calculation does not check such conditions. Describe them in the notes and check the amount yourself. Rules are entered by hand; there is no import yet.' })}
      </p>

      {hasBrackets(form.method) && (
        <WideModalSection columns={1}>
          <div className="space-y-2">
            <div className="grid grid-cols-[1fr_8rem_2rem] gap-2 text-xs text-content-secondary">
              <span>{t('local_charges.up_to', { defaultValue: 'Up to and including' })}</span>
              <span>{t('local_charges.rate_pct', { defaultValue: 'Rate, %' })}</span>
              <span />
            </div>
            {form.brackets.map((bracket, i) => (
              <div key={i} className="grid grid-cols-[1fr_8rem_2rem] items-center gap-2">
                <input
                  className={`oe-input tabular-nums ${bad(`up_to_${i}`) ? 'border-semantic-error' : ''}`}
                  inputMode="decimal"
                  aria-label={t('local_charges.up_to', { defaultValue: 'Up to and including' })}
                  placeholder={i === last ? t('local_charges.no_limit', { defaultValue: 'No upper limit' }) : undefined}
                  value={bracket.up_to}
                  onChange={(e) => setBracket(i, { up_to: e.target.value })}
                />
                <input
                  className={`oe-input tabular-nums ${bad(`bracket_rate_${i}`) ? 'border-semantic-error' : ''}`}
                  inputMode="decimal"
                  aria-label={t('local_charges.rate_pct', { defaultValue: 'Rate, %' })}
                  value={bracket.rate_pct}
                  onChange={(e) => setBracket(i, { rate_pct: e.target.value })}
                />
                <Button
                  variant="ghost"
                  size="sm"
                  icon={<X size={14} />}
                  aria-label={t('common.remove', { defaultValue: 'Remove' })}
                  disabled={form.brackets.length === 1}
                  onClick={() => set({ brackets: form.brackets.filter((_, k) => k !== i) })}
                />
              </div>
            ))}
            <Button variant="secondary" size="sm" icon={<Plus size={14} />} onClick={() => set({ brackets: [...form.brackets, { up_to: '', rate_pct: '' }] })}>
              {t('local_charges.add_bracket', { defaultValue: 'Add bracket' })}
            </Button>
          </div>
        </WideModalSection>
      )}

      {form.method !== 'fixed' && (
        <WideModalSection columns={3}>
          <WideModalField label={t('local_charges.exempt_amount', { defaultValue: 'Exempt amount' })} hint={t('local_charges.exempt_amount_hint', { defaultValue: 'Taken off first. The brackets apply to the rest.' })} error={bad('exempt_amount')}>
            <input className="oe-input tabular-nums" inputMode="decimal" value={form.exempt_amount} onChange={(e) => set({ exempt_amount: e.target.value })} />
          </WideModalField>
          <WideModalField label={t('local_charges.minimum', { defaultValue: 'Minimum charge' })} error={bad('minimum')}>
            <input className="oe-input tabular-nums" inputMode="decimal" value={form.minimum} onChange={(e) => set({ minimum: e.target.value })} />
          </WideModalField>
          <WideModalField label={t('local_charges.maximum', { defaultValue: 'Maximum charge' })} error={bad('maximum')}>
            <input className="oe-input tabular-nums" inputMode="decimal" value={form.maximum} onChange={(e) => set({ maximum: e.target.value })} />
          </WideModalField>
        </WideModalSection>
      )}

      <WideModalSection columns={2}>
        <WideModalField label={t('local_charges.valid_from', { defaultValue: 'Valid from' })} required error={bad('valid_from')}>
          <input type="date" className="oe-input" value={form.valid_from} onChange={(e) => set({ valid_from: e.target.value })} />
        </WideModalField>
        <WideModalField label={t('local_charges.valid_until', { defaultValue: 'Valid until' })} error={bad('valid_until')}>
          <input type="date" className="oe-input" value={form.valid_until} onChange={(e) => set({ valid_until: e.target.value })} />
        </WideModalField>
        <WideModalField label={t('local_charges.source', { defaultValue: 'Source' })} hint={t('local_charges.source_hint', { defaultValue: 'Name and number of the ordinance or fee schedule' })} span={2}>
          <input className="oe-input" maxLength={500} value={form.source_title} onChange={(e) => set({ source_title: e.target.value })} />
        </WideModalField>
        <WideModalField label={t('local_charges.article', { defaultValue: 'Article or section' })}>
          <input className="oe-input" maxLength={200} value={form.source_article} onChange={(e) => set({ source_article: e.target.value })} />
        </WideModalField>
        <WideModalField label={t('local_charges.link', { defaultValue: 'Link' })} error={bad('source_url')}>
          <input type="url" className="oe-input" placeholder="https://" maxLength={1000} value={form.source_url} onChange={(e) => set({ source_url: e.target.value })} />
        </WideModalField>
        <WideModalField label={t('local_charges.exemptions', { defaultValue: 'Exemptions' })} hint={t('local_charges.exemptions_hint', { defaultValue: 'One per line, as listed in the source.' })}>
          <textarea className="oe-textarea" rows={3} value={form.exemptions} onChange={(e) => set({ exemptions: e.target.value })} />
        </WideModalField>
        <WideModalField label={t('common.notes', { defaultValue: 'Notes' })}>
          <textarea className="oe-textarea" rows={3} maxLength={5000} value={form.notes} onChange={(e) => set({ notes: e.target.value })} />
        </WideModalField>
      </WideModalSection>
      <div aria-live="polite" className="text-sm text-semantic-error">{saveM.isError ? getErrorMessage(saveM.error) : null}</div>
    </WideModal>
  );
}
