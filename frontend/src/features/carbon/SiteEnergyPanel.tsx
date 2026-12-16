// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Energy balance per site and carrier, and the invoice -> CO2e flow: the reading is only a
// suggestion, a person confirms (or corrects) it before it reaches the company report.

import { Fragment, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, ChevronDown, ChevronRight, FileText, X } from 'lucide-react';

import { Badge, Button, Card, EmptyState } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { fmtNumber } from '@/shared/lib/formatters';
import { fetchProjectList } from '@/shared/lib/projectList';

import {
  confirmActivity,
  ENERGY_CARRIERS,
  getBranchReport,
  getEnergyBalance,
  invoiceToActivity,
  listSuggestedActivities,
  rejectActivity,
  type EnergyCarrier,
  type SiteActivity,
} from './lifecycleApi';
import { confidenceTone, confirmCorrections } from './lifecycle';

interface Site {
  id: string;
  name: string;
}

function useCarrierLabel() {
  const { t } = useTranslation();
  return (c: string) =>
    ({
      electricity: t('carbon.site.carrier_electricity', { defaultValue: 'Electricity' }),
      district_heat: t('carbon.site.carrier_district_heat', { defaultValue: 'District heat' }),
      natural_gas: t('carbon.site.carrier_natural_gas', { defaultValue: 'Natural gas' }),
      diesel: t('carbon.site.carrier_diesel', { defaultValue: 'Diesel' }),
      heating_oil: t('carbon.site.carrier_heating_oil', { defaultValue: 'Heating oil' }),
    })[c] ?? c;
}

function SuggestionRow({ row, siteName, onDone }: { row: SiteActivity; siteName: string; onDone: () => void }) {
  const { t } = useTranslation();
  const carrierLabel = useCarrierLabel();
  const [edit, setEdit] = useState({ carrier: row.carrier as string, amount: String(Number(row.activity_amount)), period: row.period });
  const [err, setErr] = useState<string | null>(null);
  const confirmM = useMutation({
    mutationFn: () => confirmActivity(row.id, confirmCorrections(row, edit)),
    onSuccess: onDone,
    onError: (e) => setErr(getErrorMessage(e)),
  });
  const rejectM = useMutation({
    mutationFn: () => rejectActivity(row.id),
    onSuccess: onDone,
    onError: (e) => setErr(getErrorMessage(e)),
  });
  const tone = confidenceTone(row.confidence);
  return (
    <tr>
      <td>{siteName}</td>
      <td>
        <select
          className="oe-select"
          aria-label={t('carbon.site.carrier', { defaultValue: 'Carrier' })}
          value={edit.carrier}
          onChange={(e) => setEdit({ ...edit, carrier: e.target.value })}
        >
          {ENERGY_CARRIERS.map((c) => (
            <option key={c} value={c}>
              {carrierLabel(c)}
            </option>
          ))}
        </select>
      </td>
      <td>
        <input
          className="oe-input w-28 text-right"
          inputMode="decimal"
          aria-label={t('carbon.site.amount', { defaultValue: 'Amount' })}
          value={edit.amount}
          onChange={(e) => setEdit({ ...edit, amount: e.target.value })}
        />{' '}
        {row.activity_unit}
      </td>
      <td>
        <input
          className="oe-input w-28"
          placeholder="YYYY-MM"
          aria-label={t('carbon.site.period', { defaultValue: 'Period' })}
          value={edit.period}
          onChange={(e) => setEdit({ ...edit, period: e.target.value })}
        />
      </td>
      <td className="text-right tabular-nums" title={row.factor_source}>
        {fmtNumber(row.co2e_kg, 0)}
      </td>
      <td>
        <Badge size="sm" variant={tone}>
          {fmtNumber(Number(row.confidence ?? 0) * 100, 0)} %
        </Badge>
        {row.document_ref && <span className="ml-1 text-xs text-content-tertiary">{row.document_ref}</span>}
        {err && <p className="text-xs text-semantic-error">{err}</p>}
      </td>
      <td className="whitespace-nowrap text-right">
        <Button size="sm" icon={<Check className="h-4 w-4" />} loading={confirmM.isPending} onClick={() => confirmM.mutate()}>
          {t('carbon.site.confirm', { defaultValue: 'Confirm' })}
        </Button>{' '}
        <Button
          size="sm"
          variant="secondary"
          icon={<X className="h-4 w-4" />}
          loading={rejectM.isPending}
          onClick={() => rejectM.mutate()}
        >
          {t('carbon.site.reject', { defaultValue: 'Reject' })}
        </Button>
      </td>
    </tr>
  );
}

function BranchDrillDown({ year }: { year: number }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState<Set<string>>(new Set());
  const q = useQuery({ queryKey: ['carbon', 'branch-report', year], queryFn: () => getBranchReport(year) });
  const rep = q.data;
  if (!rep || rep.branches.length === 0) return null;
  const tons = (kg: string) => fmtNumber(Number(kg) / 1000, 1);
  const toggle = (id: string) =>
    setOpen((cur) => {
      const next = new Set(cur);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  return (
    <Card>
      <h3 className="oe-card-title">{t('carbon.site.branch_title', { defaultValue: 'Branches and their construction projects' })}</h3>
      <p className="mt-1 text-xs text-content-tertiary">
        {t('carbon.site.branch_hint', {
          defaultValue:
            'Branch own scope 1/2 energy plus the CO2e of its construction projects. The group total is the sum of the branches.',
        })}{' '}
        {t('carbon.basis.projects_a1a5', { defaultValue: 'Projects: A1–A5 per EN 15978' })}
      </p>
      <table className="oe-table-compact mt-3 w-full">
        <thead>
          <tr className="text-left">
            <th>{t('carbon.site.site', { defaultValue: 'Site' })}</th>
            <th className="text-right">{t('carbon.site.branch_own', { defaultValue: 'Own energy (scope 1/2)' })} (t)</th>
            <th className="text-right">{t('carbon.site.branch_projects', { defaultValue: 'Construction projects' })} (t)</th>
            <th className="text-right">{t('carbon.site.branch_total_t', { defaultValue: 'Total CO2e (t)' })}</th>
          </tr>
        </thead>
        <tbody>
          {rep.branches.map((b) => (
            <Fragment key={b.id}>
              <tr className="cursor-pointer" onClick={() => toggle(b.id)} aria-expanded={open.has(b.id)}>
                <td>
                  {open.has(b.id) ? (
                    <ChevronDown className="mr-1 inline h-4 w-4" />
                  ) : (
                    <ChevronRight className="mr-1 inline h-4 w-4" />
                  )}
                  {b.name}
                </td>
                <td className="text-right tabular-nums">{tons(b.own.co2e_kg)}</td>
                <td className="text-right tabular-nums">{tons(b.projects_co2e_kg)}</td>
                <td className="text-right tabular-nums">{tons(b.co2e_kg)}</td>
              </tr>
              {open.has(b.id) &&
                (b.projects.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="pl-8 text-xs text-content-tertiary">
                      {t('carbon.site.branch_no_projects', { defaultValue: 'No construction projects linked' })}
                    </td>
                  </tr>
                ) : (
                  b.projects.map((p) => (
                    <tr key={p.id} className="text-sm">
                      <td className="pl-8">{p.name}</td>
                      <td className="text-right text-xs text-content-tertiary" title={p.activity_ids.join(', ')}>
                        {t('carbon.site.branch_project_energy', { defaultValue: 'Project energy (t)' })}: {tons(p.site_energy_co2e_kg)}
                      </td>
                      <td
                        className="text-right text-xs text-content-tertiary"
                        title={p.inventory_id ? `${t('carbon.site.branch_sources', { defaultValue: 'Sources' })}: ${p.inventory_id} (${p.entries})` : ''}
                      >
                        {t('carbon.site.branch_embodied', { defaultValue: 'Embodied (t)' })}: {tons(p.embodied_co2e_kg)}
                      </td>
                      <td className="text-right tabular-nums">{tons(p.co2e_kg)}</td>
                    </tr>
                  ))
                ))}
            </Fragment>
          ))}
          <tr className="font-semibold">
            <td>{t('carbon.site.group', { defaultValue: 'Group' })}</td>
            <td className="text-right tabular-nums">{tons(rep.total.own_co2e_kg)}</td>
            <td className="text-right tabular-nums">{tons(rep.total.projects_co2e_kg)}</td>
            <td className="text-right tabular-nums">{tons(rep.total.co2e_kg)}</td>
          </tr>
        </tbody>
      </table>
    </Card>
  );
}

export function SiteEnergyPanel() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const carrierLabel = useCarrierLabel();
  const [year, setYear] = useState(new Date().getFullYear() - 1);
  const [form, setForm] = useState({ project_id: '', text: '', carrier: '', amount: '', unit: '', period: '' });
  const [err, setErr] = useState<string | null>(null);

  const sitesQ = useQuery({ queryKey: ['projects'], queryFn: () => fetchProjectList<Site[]>(), staleTime: 5 * 60_000 });
  const sites = sitesQ.data ?? [];
  const siteName = (id: string | null) => sites.find((s) => s.id === id)?.name ?? '';
  const balanceQ = useQuery({ queryKey: ['carbon', 'energy-balance', year], queryFn: () => getEnergyBalance(year) });
  const suggestedQ = useQuery({ queryKey: ['carbon', 'suggested', year], queryFn: () => listSuggestedActivities(year) });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['carbon', 'energy-balance'] });
    qc.invalidateQueries({ queryKey: ['carbon', 'branch-report'] });
    qc.invalidateQueries({ queryKey: ['carbon', 'suggested'] });
    qc.invalidateQueries({ queryKey: ['carbon', 'company-reports'] });
  };
  const readM = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = { project_id: form.project_id, reporting_year: year };
      for (const k of ['text', 'carrier', 'amount', 'unit', 'period'] as const) if (form[k]) body[k] = form[k];
      return invoiceToActivity(body as unknown as Parameters<typeof invoiceToActivity>[0]);
    },
    onSuccess: (row) => {
      setErr(null);
      setForm({ ...form, text: '', carrier: '', amount: '', unit: '', period: '' });
      if (row.period) setYear(Number(row.period.slice(0, 4)));
      refresh();
    },
    onError: (e) => setErr(getErrorMessage(e)),
  });

  const bal = balanceQ.data;
  const suggested = suggestedQ.data ?? [];
  const usedCarriers = ENERGY_CARRIERS.filter((c) => bal?.by_carrier[c]);

  return (
    <div className="space-y-4">
      <Card>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="oe-card-title">{t('carbon.site.title', { defaultValue: 'Energy balance per site' })}</h3>
          <input
            className="oe-input w-24"
            type="number"
            aria-label={t('carbon.lc.year', { defaultValue: 'Year' })}
            value={year}
            onChange={(e) => setYear(Number(e.target.value))}
          />
        </div>
        <p className="mt-1 text-xs text-content-tertiary">
          {t('carbon.site.hint', {
            defaultValue:
              'A site is a project. Read an energy invoice into a suggested CO2e figure; only confirmed figures count here and in the company report.',
          })}
        </p>
        <div className="mt-3 grid gap-2 md:grid-cols-2">
          <div className="space-y-2">
            <select
              className="oe-select w-full"
              aria-label={t('carbon.site.site', { defaultValue: 'Site' })}
              value={form.project_id}
              onChange={(e) => setForm({ ...form, project_id: e.target.value })}
            >
              <option value="">{t('carbon.site.pick_site', { defaultValue: 'Select a site' })}</option>
              {sites.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
            <textarea
              className="oe-input min-h-24 w-full"
              placeholder={t('carbon.site.invoice_text', { defaultValue: 'Paste the invoice text' })}
              value={form.text}
              onChange={(e) => setForm({ ...form, text: e.target.value })}
            />
          </div>
          <div className="grid grid-cols-2 content-start gap-2">
            <select
              className="oe-select"
              aria-label={t('carbon.site.carrier', { defaultValue: 'Carrier' })}
              value={form.carrier}
              onChange={(e) => setForm({ ...form, carrier: e.target.value })}
            >
              <option value="">{t('carbon.site.carrier_auto', { defaultValue: 'Carrier (from text)' })}</option>
              {ENERGY_CARRIERS.map((c) => (
                <option key={c} value={c}>
                  {carrierLabel(c)}
                </option>
              ))}
            </select>
            <input
              className="oe-input"
              placeholder="YYYY-MM"
              aria-label={t('carbon.site.period', { defaultValue: 'Period' })}
              value={form.period}
              onChange={(e) => setForm({ ...form, period: e.target.value })}
            />
            <input
              className="oe-input"
              inputMode="decimal"
              placeholder={t('carbon.site.amount', { defaultValue: 'Amount' })}
              value={form.amount}
              onChange={(e) => setForm({ ...form, amount: e.target.value })}
            />
            <select
              className="oe-select"
              aria-label={t('carbon.lc.unit', { defaultValue: 'Unit' })}
              value={form.unit}
              onChange={(e) => setForm({ ...form, unit: e.target.value })}
            >
              <option value="">{t('carbon.site.unit_auto', { defaultValue: 'Unit (from text)' })}</option>
              {['kWh', 'MWh', 'L', 'm3'].map((u) => (
                <option key={u} value={u}>
                  {u}
                </option>
              ))}
            </select>
            <Button
              className="col-span-2"
              icon={<FileText className="h-4 w-4" />}
              disabled={!form.project_id || (!form.text && !(form.carrier && form.amount && form.unit))}
              disabledReason={t('carbon.site.read_needs', {
                defaultValue: 'Select a site and paste the invoice text, or give carrier, amount and unit',
              })}
              loading={readM.isPending}
              onClick={() => readM.mutate()}
            >
              {t('carbon.site.read_invoice', { defaultValue: 'Read invoice' })}
            </Button>
          </div>
        </div>
        {err && <p className="mt-2 text-sm text-semantic-error">{err}</p>}
      </Card>

      {suggested.length > 0 && (
        <Card>
          <h3 className="oe-card-title">
            {t('carbon.site.pending_title', { defaultValue: 'Suggestions waiting for confirmation' })}
          </h3>
          <table className="oe-table-compact mt-3 w-full">
            <thead>
              <tr className="text-left">
                <th>{t('carbon.site.site', { defaultValue: 'Site' })}</th>
                <th>{t('carbon.site.carrier', { defaultValue: 'Carrier' })}</th>
                <th>{t('carbon.site.amount', { defaultValue: 'Amount' })}</th>
                <th>{t('carbon.site.period', { defaultValue: 'Period' })}</th>
                <th className="text-right">{t('carbon.site.co2e_kg', { defaultValue: 'CO2e (kg)' })}</th>
                <th>{t('carbon.site.confidence', { defaultValue: 'Confidence' })}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {suggested.map((r) => (
                <SuggestionRow key={`${r.id}-${r.carrier}-${r.activity_amount}`} row={r} siteName={siteName(r.project_id)} onDone={refresh} />
              ))}
            </tbody>
          </table>
        </Card>
      )}

      <BranchDrillDown year={year} />

      {!bal || bal.sites.length === 0 ? (
        <EmptyState title={t('carbon.site.empty', { defaultValue: 'No confirmed energy data for this year yet' })} />
      ) : (
        <Card>
          <table className="oe-table-compact w-full">
            <thead>
              <tr className="text-left">
                <th>{t('carbon.site.site', { defaultValue: 'Site' })}</th>
                {usedCarriers.map((c) => (
                  <th key={c} className="text-right">
                    {carrierLabel(c)} (kWh)
                  </th>
                ))}
                <th className="text-right">{t('carbon.site.total_kwh', { defaultValue: 'Total (kWh)' })}</th>
                <th className="text-right">{t('carbon.site.co2e_t', { defaultValue: 'CO2e (t)' })}</th>
              </tr>
            </thead>
            <tbody>
              {bal.sites.map((s) => (
                <tr key={s.site_id ?? 'none'}>
                  <td>{s.site_name || t('carbon.site.no_site', { defaultValue: 'No site' })}</td>
                  {usedCarriers.map((c: EnergyCarrier) => (
                    <td key={c} className="text-right tabular-nums">
                      {fmtNumber(s.carriers.find((x) => x.carrier === c)?.energy_kwh ?? 0, 0)}
                    </td>
                  ))}
                  <td className="text-right tabular-nums">{fmtNumber(s.energy_kwh, 0)}</td>
                  <td className="text-right tabular-nums">{fmtNumber(Number(s.co2e_kg) / 1000, 1)}</td>
                </tr>
              ))}
              <tr className="font-semibold">
                <td>{t('carbon.site.group', { defaultValue: 'Group' })}</td>
                {usedCarriers.map((c) => (
                  <td key={c} className="text-right tabular-nums">
                    {fmtNumber(bal.by_carrier[c]?.energy_kwh ?? 0, 0)}
                  </td>
                ))}
                <td className="text-right tabular-nums">{fmtNumber(bal.total.energy_kwh, 0)}</td>
                <td className="text-right tabular-nums">{fmtNumber(Number(bal.total.co2e_kg) / 1000, 1)}</td>
              </tr>
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
}
