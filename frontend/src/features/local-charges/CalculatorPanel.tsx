// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Trash2 } from 'lucide-react';
import { Badge, Button, Card, ConfirmDialog, CountryCombobox, DateDisplay, KpiBand, MoneyDisplay } from '@/shared/ui';
import { CurrencyPicker } from '@/shared/ui/CurrencyPicker';
import { getErrorMessage } from '@/shared/lib/api';
import { fmtNumber, fmtList } from '@/shared/lib/formatters';
import { useToastStore } from '@/stores/useToastStore';
import { BASES, localChargesApi, type BaseCode, type CalculateRequest, type CalculationResult, type Charge, type ChargeLine, type Place, type SavedCalculation } from './api';
import { baseLabel, methodLabel, statusHint, statusLabel } from './labels';
import { basesToAsk, canClaimExemption, exactDecimal, isSettled, STATUS_VARIANT } from './logic';

/** Digits as they are: a rate of 0.125 must not read as 0.13. */
const num = (value: string) => fmtNumber(value, value.split('.')[1]?.length ?? 0);

const placeText = (p: Place) => fmtList([p.municipality, p.region, p.country].filter(Boolean));

function LineSource({ line }: { line: ChargeLine }) {
  return (
    <ul className="space-y-1">
      {line.rules.map((r) => (
        <li key={r.rule_id}>
          {/^https?:\/\//i.test(r.source_url) ? (
            <a href={r.source_url} target="_blank" rel="noopener noreferrer" className="text-oe-blue-text hover:underline">{r.source_title || r.source_url}</a>
          ) : (
            r.source_title
          )}
          <span className="block text-xs text-content-tertiary">{fmtList([r.source_article, r.place, `v${r.version}`].filter(Boolean))}</span>
        </li>
      ))}
    </ul>
  );
}

/** Every charge of a calculation with its steps, so the amount can be checked by hand. */
export function ChargeLines({ result, claimed, onClaim }: { result: CalculationResult; claimed?: string[]; onClaim?: (name: string, on: boolean) => void }) {
  const { t } = useTranslation();
  if (result.charges.length === 0) {
    return <p className="text-sm text-content-secondary">{t('local_charges.no_rule_here', { defaultValue: 'No rule covers this place on this day.' })}</p>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="oe-table w-full">
        <thead>
          <tr>
            <th scope="col" className="text-start">{t('local_charges.charge', { defaultValue: 'Charge' })}</th>
            <th scope="col" className="text-start">{t('local_charges.method', { defaultValue: 'Calculation' })}</th>
            <th scope="col" className="text-start">{t('local_charges.source', { defaultValue: 'Source' })}</th>
            <th scope="col" className="text-end">{t('common.total', { defaultValue: 'Total' })}</th>
          </tr>
        </thead>
        <tbody>
          {result.charges.map((line) => (
            <tr key={line.charge_code} className="align-top">
              <td>
                <span className="font-medium">{line.charge_name}</span>
                <span className="mt-1 block"><Badge variant={STATUS_VARIANT[line.status]} size="sm">{statusLabel(t, line.status)}</Badge></span>
                {line.exemptions.length > 0 && onClaim && line.exemptions.map((name) => (
                  <label key={name} className="mt-1 flex items-center gap-2 text-xs text-content-secondary">
                    <input type="checkbox" disabled={!canClaimExemption(line)} checked={canClaimExemption(line) && (claimed?.includes(name) ?? false)} onChange={(e) => onClaim(name, e.target.checked)} />
                    {t('local_charges.status_exempt', { defaultValue: 'Exempt' })}: {name}
                  </label>
                ))}
                {line.exemptions.length > 0 && onClaim && line.reviewed === false && (
                  <span className="mt-1 block text-xs text-content-tertiary">{t('local_charges.exemption_unreviewed', { defaultValue: 'An exemption can be claimed once the rule is reviewed.' })}</span>
                )}
              </td>
              <td className="text-content-secondary">
                {line.status !== 'exempt' && line.steps.map((s, i) => (
                  <span key={i} dir="ltr" className="block tabular-nums">{`${num(s.on)} × ${num(s.rate_pct)} % = ${num(s.amount)}`}</span>
                ))}
                {line.steps.length > 1 && <span className="block text-xs text-content-tertiary">{methodLabel(t, line.method)}</span>}
                {line.steps.length === 0 && line.method === 'fixed' && line.amount && methodLabel(t, 'fixed')}
                {line.limited_by && (
                  <span className="block text-xs">
                    {line.limited_by === 'minimum' ? t('local_charges.minimum', { defaultValue: 'Minimum charge' }) : t('local_charges.maximum', { defaultValue: 'Maximum charge' })}
                  </span>
                )}
                {statusHint(t, line.status) && <span className="block text-xs">{statusHint(t, line.status)}</span>}
                {line.pending_rule_id && <span className="block text-xs text-semantic-warning">{t('local_charges.pending', { defaultValue: 'A newer version is waiting for review' })}</span>}
                {line.duplicates && line.duplicates.length > 0 && (
                  <span className="block text-xs text-semantic-warning">
                    {t('local_charges.duplicate_pending', { defaultValue: 'Another rule for this charge is waiting for review and is not counted' })}: {line.duplicates.map((d) => fmtList([d.source_title, d.place, `v${d.version}`].filter(Boolean))).join('; ')}
                  </span>
                )}
                {line.notes && <span className="block whitespace-pre-line text-xs text-content-tertiary">{line.notes}</span>}
              </td>
              <td><LineSource line={line} /></td>
              <td className={`text-end tabular-nums ${isSettled(line.status) ? '' : 'text-content-tertiary'}`}>
                <MoneyDisplay amount={line.amount} currency={result.currency} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

interface CalculatorPanelProps {
  charges: Charge[];
  projectId: string;
  initialPlace: Place;
  initialCurrency: string;
  canWrite: boolean;
}

/** Place, date and amounts in; every local charge out, each with its rule and steps. */
export function CalculatorPanel({ charges, projectId, initialPlace, initialCurrency, canWrite }: CalculatorPanelProps) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [place, setPlace] = useState<Place>(initialPlace);
  const [currency, setCurrency] = useState(initialCurrency);
  const [on, setOn] = useState('');
  const [amounts, setAmounts] = useState<Partial<Record<BaseCode, string>>>({});
  const [request, setRequest] = useState<CalculateRequest | null>(null);
  const [deleting, setDeleting] = useState<SavedCalculation | null>(null);

  const namesQ = useQuery({
    queryKey: ['local-charges', 'names', place.country],
    queryFn: () => localChargesApi.names(place.country),
    enabled: place.country.length === 2,
  });
  // If the bases cannot be loaded, every amount is asked for rather than one left out.
  const bases = namesQ.isError ? [...BASES] : basesToAsk(namesQ.data?.bases ?? [], BASES);
  const parsed = bases.map((b) => [b, exactDecimal(amounts[b] ?? '')] as const);
  const ready = place.country.length === 2 && !namesQ.isLoading && /^[A-Za-z]{3}$/.test(currency) && !!on && parsed.every(([, v]) => v !== undefined);
  const known = charges.map((c) => c.current).filter((r) => r.country === place.country);
  const regions = [...new Set(known.map((r) => r.region).filter(Boolean))];
  const municipalities = [...new Set(known.map((r) => r.municipality).filter(Boolean))];

  const resultQ = useQuery({
    queryKey: ['local-charges', 'calculate', request],
    queryFn: () => localChargesApi.calculate(request as CalculateRequest),
    enabled: request !== null,
  });
  const savedQ = useQuery({
    queryKey: ['local-charges', 'saved', projectId],
    queryFn: () => localChargesApi.saved(projectId),
    enabled: !!projectId,
  });
  const onError = (e: unknown) => addToast({ type: 'error', title: getErrorMessage(e) });
  const refresh = () => void qc.invalidateQueries({ queryKey: ['local-charges', 'saved', projectId] });
  const saveM = useMutation({ mutationFn: (body: CalculateRequest) => localChargesApi.save(projectId, body), onSuccess: refresh, onError });
  const deleteM = useMutation({ mutationFn: localChargesApi.deleteSaved, onSuccess: refresh, onError, onSettled: () => setDeleting(null) });

  /** A changed input makes the shown amounts wrong, so they go until the next calculation. */
  const edit = (change: () => void) => {
    change();
    setRequest(null);
  };
  const run = () =>
    setRequest({
      ...place,
      on,
      currency,
      bases: Object.fromEntries(parsed.filter(([, v]) => v != null)) as CalculateRequest['bases'],
      exemptions: [],
    });
  const claim = (name: string, checked: boolean) =>
    setRequest((r) => r && { ...r, exemptions: checked ? [...r.exemptions, name] : r.exemptions.filter((e) => e !== name) });

  const result = request ? resultQ.data : undefined;
  const open = result?.charges.filter((c) => !isSettled(c.status)).length ?? 0;
  const saved = savedQ.data?.items ?? [];

  return (
    <div className="space-y-5">
      <Card className="p-4">
        <form className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4" onSubmit={(e) => { e.preventDefault(); if (ready) run(); }}>
          <div>
            <label className="oe-label" htmlFor="lc-calc-country">{t('local_charges.country', { defaultValue: 'Country' })}</label>
            <CountryCombobox id="lc-calc-country" value={place.country} onChange={(country) => edit(() => setPlace({ ...place, country }))} />
          </div>
          <div>
            <label className="oe-label" htmlFor="lc-calc-region">{t('local_charges.region', { defaultValue: 'Region' })}</label>
            <input id="lc-calc-region" className="oe-input w-full" list="lc-calc-regions" maxLength={120} value={place.region} onChange={(e) => edit(() => setPlace({ ...place, region: e.target.value }))} />
            <datalist id="lc-calc-regions">{regions.map((r) => <option key={r} value={r} />)}</datalist>
          </div>
          <div>
            <label className="oe-label" htmlFor="lc-calc-municipality">{t('local_charges.municipality', { defaultValue: 'Municipality' })}</label>
            <input id="lc-calc-municipality" className="oe-input w-full" list="lc-calc-municipalities" maxLength={160} value={place.municipality} onChange={(e) => edit(() => setPlace({ ...place, municipality: e.target.value }))} />
            <datalist id="lc-calc-municipalities">{municipalities.map((m) => <option key={m} value={m} />)}</datalist>
          </div>
          <div>
            <label className="oe-label" htmlFor="lc-calc-date">{t('local_charges.due_date', { defaultValue: 'Date the charge is due' })}</label>
            <input id="lc-calc-date" type="date" className="oe-input w-full" value={on} onChange={(e) => edit(() => setOn(e.target.value))} />
          </div>
          <div>
            <label className="oe-label" htmlFor="lc-calc-currency">{t('common.currency', { defaultValue: 'Currency' })}</label>
            <CurrencyPicker id="lc-calc-currency" value={currency} onChange={(code) => edit(() => setCurrency(code))} />
          </div>
          {parsed.map(([base, value]) => (
            <div key={base}>
              <label className="oe-label" htmlFor={`lc-calc-${base}`}>{baseLabel(t, base)}</label>
              <input
                id={`lc-calc-${base}`}
                className={`oe-input w-full tabular-nums ${value === undefined ? 'border-semantic-error' : ''}`}
                inputMode="decimal"
                aria-invalid={value === undefined}
                value={amounts[base] ?? ''}
                onChange={(e) => edit(() => setAmounts({ ...amounts, [base]: e.target.value }))}
              />
            </div>
          ))}
          <div className="flex items-end">
            <Button type="submit" variant="primary" disabled={!ready || resultQ.isFetching}>{t('local_charges.tab_calculate', { defaultValue: 'Calculate' })}</Button>
          </div>
        </form>
        {resultQ.isError && <p role="alert" className="mt-3 text-sm text-semantic-error">{getErrorMessage(resultQ.error)}</p>}
      </Card>

      {result && (
        <>
          <KpiBand
            columns={3}
            items={[
              { key: 'total', label: t('local_charges.total', { defaultValue: 'Total, reviewed' }), value: <MoneyDisplay amount={result.total} currency={result.currency} />, tone: result.complete ? 'success' : undefined },
              { key: 'provisional', label: t('local_charges.provisional_total', { defaultValue: 'Not reviewed, not included' }), value: <MoneyDisplay amount={result.provisional_total} currency={result.currency} /> },
              { key: 'open', label: t('local_charges.still_open', { defaultValue: 'Still open' }), value: open, tone: open ? 'warning' : undefined },
            ]}
          />
          <Card className="space-y-3 p-4">
            <ChargeLines result={result} claimed={request?.exemptions} onClaim={claim} />
            {projectId && canWrite && (
              <Button variant="secondary" disabled={saveM.isPending || resultQ.isFetching} onClick={() => request && saveM.mutate(request)}>
                {t('local_charges.save', { defaultValue: 'Save to project' })}
              </Button>
            )}
          </Card>
        </>
      )}

      {saved.length > 0 && (
        <Card className="space-y-2 p-4">
          <h2 className="oe-section-title">{t('local_charges.saved_title', { defaultValue: 'Saved calculations' })}</h2>
          {saved.map((s) => (
            <details key={s.id} className="border-t border-border-light py-2">
              <summary className="cursor-pointer text-sm">
                <span className="inline-flex flex-wrap items-center gap-3">
                  <DateDisplay value={s.on_date} />
                  <span>{placeText(s)}</span>
                  <span className="font-medium tabular-nums"><MoneyDisplay amount={s.total} currency={s.currency} /></span>
                  {!s.complete && <Badge variant="warning" size="sm">{t('local_charges.status_incomplete', { defaultValue: 'Incomplete' })}</Badge>}
                  {s.outdated && <Badge variant="warning" size="sm">{t('local_charges.outdated', { defaultValue: 'Rules changed since' })}</Badge>}
                </span>
              </summary>
              <div className="mt-2 space-y-2">
                <ChargeLines result={s} />
                {canWrite && (
                  <Button variant="ghost" size="sm" icon={<Trash2 size={14} />} disabled={deleteM.isPending} onClick={() => setDeleting(s)}>
                    {t('common.delete', { defaultValue: 'Delete' })}
                  </Button>
                )}
              </div>
            </details>
          ))}
        </Card>
      )}
      <ConfirmDialog
        open={deleting !== null}
        variant="danger"
        title={t('common.delete', { defaultValue: 'Delete' })}
        message={deleting ? fmtList([t('local_charges.saved_title', { defaultValue: 'Saved calculations' }), placeText(deleting), deleting.on_date]) : ''}
        confirmLabel={t('common.delete', { defaultValue: 'Delete' })}
        loading={deleteM.isPending}
        onConfirm={() => deleting && deleteM.mutate(deleting.id)}
        onCancel={() => setDeleting(null)}
      />
    </div>
  );
}
