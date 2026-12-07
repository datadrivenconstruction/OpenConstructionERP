// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Order-quantity panel for one measurement: supporting materials, roll goods or
 * sheet goods. Inputs on the left, the figures and layout preview on the right,
 * and a bill bar that sends the result into a bill with its formulas intact.
 * Every number comes from the server; a failed request shows its reason
 * instead of stale figures.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Check, FileSpreadsheet } from 'lucide-react';
import { boqApi } from '@/features/boq/api';
import { LayoutPreview } from './LayoutPreview';
import { addOrderToBill } from './bill';
import type { Region } from './region';
import {
  listPresets,
  orderQuantities,
  planRolls,
  planSheets,
  type AssemblyPayload,
  type OrderResult,
  type RollPlan,
  type SheetPlan,
  type WithAssembly,
} from './materialsApi';

type Mode = 'supporting' | 'rolls' | 'sheets';

export interface MaterialsBase {
  qty: number;
  unit: string;
  basis: 'area' | 'length';
}

function Field({ id, label, value, onChange, suffix }: { id: string; label: string; value: string; onChange: (v: string) => void; suffix?: string }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <label htmlFor={id} className="text-sm text-content-secondary">
        {label}
      </label>
      <span className="flex items-center gap-1.5">
        <input id={id} inputMode="decimal" value={value} onChange={(e) => onChange(e.target.value)} className="oe-input oe-input-sm w-24 text-right tabular-nums" />
        <span className="w-6 text-2xs text-content-tertiary">{suffix}</span>
      </span>
    </div>
  );
}

const num = (v: string) => Number(v.replace(',', '.'));
const ok = (...vs: string[]) => vs.every((v) => v.trim() !== '' && Number.isFinite(num(v)) && num(v) >= 0);
const tabCls = (on: boolean) =>
  `rounded-md px-3 py-1.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue ${on ? 'bg-oe-blue text-white' : 'text-content-secondary hover:text-content-primary'}`;

export function MaterialsPanel({ region, base, projectId }: { region: Region | null; base: MaterialsBase | null; projectId?: string }) {
  const { t } = useTranslation();
  const [mode, setMode] = useState<Mode>(base ? 'supporting' : 'rolls');
  const [preset, setPreset] = useState('');
  const [w, setW] = useState('1.83');
  const [l, setL] = useState('25');
  const [lap, setLap] = useState('0');
  const [uw, setUw] = useState('0.6');
  const [uh, setUh] = useState('0.3');
  const [gap, setGap] = useState('0.003');
  const [reserve, setReserve] = useState('5');
  const [running, setRunning] = useState(true);
  const code = useState(() => `TKM-${Date.now().toString(36).toUpperCase()}`)[0];

  const presets = useQuery({ queryKey: ['takeoff-material-presets'], queryFn: listPresets, staleTime: Infinity });
  const usable = (presets.data?.presets ?? []).filter((p) => !base || p.basis === base.basis);
  const chosen = preset || usable[0]?.key || '';
  const lu = region?.lengthUnit ?? 'm';

  const order = useMutation({
    mutationFn: () =>
      orderQuantities({ project_id: projectId, base_qty: base?.qty, base_unit: base?.unit, preset: chosen, assembly_code: code, assembly_name: usable.find((p) => p.key === chosen)?.label }),
  });
  const rolls = useMutation({
    mutationFn: () =>
      planRolls({ project_id: projectId, length_unit: lu, polygon: region?.polygon, roll: { width: num(w), length: num(l), overlap: num(lap) }, direction_deg: null, assembly_code: code, description: t('takeoff_materials.rolls', { defaultValue: 'Roll goods' }) }),
  });
  const sheets = useMutation({
    mutationFn: () =>
      planSheets({
        project_id: projectId,
        length_unit: lu,
        polygon: region?.polygon,
        unit: { width: num(uw), height: num(uh), gap: num(gap), waste_pct: num(reserve), pattern: running ? 'running' : 'grid', min_cut: 0.05 },
        angle_deg: null,
        assembly_code: code,
        description: t('takeoff_materials.sheets', { defaultValue: 'Tiles and boards' }),
      }),
  });
  const run = mode === 'supporting' ? order : mode === 'rolls' ? rolls : sheets;
  const needsRegion = mode !== 'supporting';
  const ready =
    mode === 'supporting'
      ? !!base && !!chosen
      : !!region && (mode === 'rolls' ? ok(w, l, lap) && num(w) > 0 && num(l) > 0 : ok(uw, uh, gap, reserve) && num(uw) > 0 && num(uh) > 0);
  const err = run.error as { message?: string } | null;
  const payload: AssemblyPayload | undefined = (mode === 'supporting' ? order.data : mode === 'rolls' ? rolls.data : sheets.data)?.assembly;

  return (
    <section className="grid gap-6 lg:grid-cols-[320px_minmax(0,1fr)]" aria-label={t('takeoff_materials.title', { defaultValue: 'Order quantities' })} data-testid="materials-panel">
      <div className="space-y-4">
        <div role="tablist" className="inline-flex flex-wrap gap-0.5 rounded-lg border border-border bg-surface-secondary/40 p-0.5">
          {(['supporting', 'rolls', 'sheets'] as const).map((m) => (
            <button key={m} role="tab" aria-selected={mode === m} onClick={() => setMode(m)} className={tabCls(mode === m)} data-testid={`materials-tab-${m}`}>
              {m === 'supporting'
                ? t('takeoff_materials.supporting', { defaultValue: 'Supporting' })
                : m === 'rolls'
                  ? t('takeoff_materials.rolls', { defaultValue: 'Roll goods' })
                  : t('takeoff_materials.sheets', { defaultValue: 'Tiles and boards' })}
            </button>
          ))}
        </div>

        {mode === 'supporting' && (
          <div className="space-y-2.5">
            <div className="flex items-baseline justify-between text-sm">
              <span className="text-content-secondary">{t('takeoff_materials.measured', { defaultValue: 'Measured' })}</span>
              <span className="font-semibold tabular-nums text-content-primary">{base ? `${base.qty.toFixed(2)} ${base.unit}` : '—'}</span>
            </div>
            <label htmlFor="mat-preset" className="block text-sm text-content-secondary">
              {t('takeoff_materials.condition', { defaultValue: 'Condition' })}
            </label>
            <select id="mat-preset" value={chosen} onChange={(e) => setPreset(e.target.value)} className="oe-input w-full">
              {usable.map((p) => (
                <option key={p.key} value={p.key}>
                  {p.label}
                </option>
              ))}
            </select>
            <p className="text-2xs text-content-tertiary">{t('takeoff_materials.typical_note', { defaultValue: 'Typical coverage figures: check them against the product data sheet. Every figure becomes an editable assembly parameter.' })}</p>
          </div>
        )}
        {mode === 'rolls' && (
          <div className="space-y-2.5">
            <Field id="mat-w" label={t('takeoff_materials.roll_width', { defaultValue: 'Roll width' })} value={w} onChange={setW} suffix={lu} />
            <Field id="mat-l" label={t('takeoff_materials.roll_length', { defaultValue: 'Roll length' })} value={l} onChange={setL} suffix={lu} />
            <Field id="mat-lap" label={t('takeoff_materials.overlap', { defaultValue: 'Seam overlap' })} value={lap} onChange={setLap} suffix={lu} />
          </div>
        )}
        {mode === 'sheets' && (
          <div className="space-y-2.5">
            <Field id="mat-uw" label={t('takeoff_materials.unit_width', { defaultValue: 'Unit width' })} value={uw} onChange={setUw} suffix={lu} />
            <Field id="mat-uh" label={t('takeoff_materials.unit_height', { defaultValue: 'Unit height' })} value={uh} onChange={setUh} suffix={lu} />
            <Field id="mat-gap" label={t('takeoff_materials.gap', { defaultValue: 'Joint' })} value={gap} onChange={setGap} suffix={lu} />
            <Field id="mat-res" label={t('takeoff_materials.reserve', { defaultValue: 'Breakage reserve' })} value={reserve} onChange={setReserve} suffix="%" />
            <label className="flex items-center gap-2 text-sm text-content-secondary">
              <input type="checkbox" checked={running} onChange={(e) => setRunning(e.target.checked)} />
              {t('takeoff_materials.running_bond', { defaultValue: 'Running bond' })}
            </label>
          </div>
        )}

        <button disabled={!ready || run.isPending} onClick={() => run.mutate()} className="oe-btn oe-btn-primary w-full focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue disabled:opacity-50" data-testid="materials-run">
          {run.isPending
            ? t('takeoff_materials.optimising', { defaultValue: 'Working it out' })
            : mode === 'supporting'
              ? t('takeoff_materials.calculate', { defaultValue: 'Calculate order' })
              : t('takeoff_materials.optimise', { defaultValue: 'Optimise layout' })}
        </button>
        {needsRegion && !region && (
          <p className="text-sm text-content-tertiary" data-testid="materials-empty">
            {t('takeoff_materials.need_region', { defaultValue: 'This needs an area measurement on a sheet with a calibrated scale.' })}
          </p>
        )}
        {err && (
          <p role="alert" className="text-sm text-semantic-error" data-testid="materials-error">
            {err.message ?? t('takeoff_materials.failed', { defaultValue: 'The layout could not be planned.' })}
          </p>
        )}
      </div>

      <div aria-live="polite" className="min-w-0 space-y-4">
        {run.isPending && <div className="h-40 animate-pulse rounded-lg bg-surface-secondary" data-testid="materials-loading" />}
        {!run.isPending && !run.data && !err && (
          <div className="flex h-40 items-center justify-center rounded-lg border border-dashed border-border text-sm text-content-tertiary" data-testid="materials-idle">
            {t('takeoff_materials.idle', { defaultValue: 'The order appears here.' })}
          </div>
        )}
        {!run.isPending && mode === 'supporting' && order.data && <OrderResultView result={order.data} />}
        {!run.isPending && mode === 'rolls' && rolls.data && <RollResult plan={rolls.data} />}
        {!run.isPending && mode === 'sheets' && sheets.data && <SheetResult plan={sheets.data} />}
        {!run.isPending && payload && <BillBar payload={payload} projectId={projectId} measured={mode === 'supporting' ? base?.qty : undefined} />}
      </div>
    </section>
  );
}

function BillBar({ payload, projectId, measured }: { payload: AssemblyPayload; projectId?: string; measured?: number }) {
  const { t } = useTranslation();
  const [boqId, setBoqId] = useState('');
  const boqs = useQuery({ queryKey: ['takeoff-materials-boqs', projectId], queryFn: () => boqApi.list(projectId as string), enabled: !!projectId });
  const target = boqId || boqs.data?.[0]?.id || '';
  const add = useMutation({ mutationFn: () => addOrderToBill(payload, target, projectId, measured) });
  const err = add.error as { message?: string } | null;
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-lg border border-border bg-surface-secondary/40 p-3" data-testid="bill-bar">
      <FileSpreadsheet size={16} className="text-content-tertiary" aria-hidden />
      <div className="min-w-0 flex-1 text-sm text-content-secondary">
        {t('takeoff_materials.to_bill', { defaultValue: 'Add to bill as an assembly. Quantities stay formulas you can edit there.' })}
      </div>
      {!projectId || (boqs.isSuccess && !boqs.data?.length) ? (
        <span className="text-sm text-content-tertiary" data-testid="bill-none">
          {t('takeoff_materials.no_bill', { defaultValue: 'No bill in this project yet.' })}
        </span>
      ) : (
        <>
          <select aria-label={t('takeoff_materials.bill', { defaultValue: 'Bill' })} value={target} onChange={(e) => setBoqId(e.target.value)} className="oe-input oe-input-sm max-w-[14rem]">
            {(boqs.data ?? []).map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
          <button disabled={!target || add.isPending || add.isSuccess} onClick={() => add.mutate()} className="oe-btn oe-btn-primary oe-btn-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue disabled:opacity-60" data-testid="bill-add">
            {add.isSuccess ? (
              <span className="inline-flex items-center gap-1">
                <Check size={14} aria-hidden /> {t('takeoff_materials.added', { defaultValue: 'Added' })}
              </span>
            ) : (
              t('takeoff_materials.add_to_bill', { defaultValue: 'Add to bill' })
            )}
          </button>
        </>
      )}
      {err && (
        <p role="alert" className="basis-full text-sm text-semantic-error" data-testid="bill-error">
          {err.message ?? t('takeoff_materials.bill_failed', { defaultValue: 'Could not add to the bill.' })}
        </p>
      )}
    </div>
  );
}

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border border-border px-3 py-2">
      <div className="text-2xs uppercase tracking-wide text-content-tertiary">{label}</div>
      <div className="text-xl font-semibold tabular-nums text-content-primary">{value}</div>
      {hint && <div className="text-2xs text-content-tertiary">{hint}</div>}
    </div>
  );
}

function OrderResultView({ result }: { result: OrderResult }) {
  const { t } = useTranslation();
  return (
    <div className="overflow-x-auto rounded-lg border border-border" data-testid="order-lines">
      <table className="w-full text-sm tabular-nums">
        <thead className="bg-surface-secondary/50 text-left text-2xs uppercase tracking-wide text-content-tertiary">
          <tr>
            <th className="px-3 py-2">{t('takeoff_materials.material', { defaultValue: 'Material' })}</th>
            <th className="px-3 text-right">{t('takeoff_materials.need', { defaultValue: 'Need' })}</th>
            <th className="px-3 text-right">{t('takeoff_materials.order', { defaultValue: 'Order' })}</th>
            <th className="px-3 text-right">{t('takeoff_materials.surplus', { defaultValue: 'Left over' })}</th>
          </tr>
        </thead>
        <tbody>
          {result.lines.map((ln) => (
            <tr key={ln.key} className="border-t border-border/60 align-top">
              <td className="px-3 py-2">
                <div className="font-medium text-content-primary">{ln.label}</div>
                <details className="text-2xs text-content-tertiary">
                  <summary className="cursor-pointer select-none hover:text-content-secondary">{t('takeoff_materials.how', { defaultValue: 'How it is worked out' })}</summary>
                  <p className="mt-1">{ln.trace}</p>
                  <code className="mt-1 block break-all font-mono">{ln.formula}</code>
                  {ln.warnings.map((wn) => (
                    <p key={wn} className="mt-1 text-semantic-warning">
                      {wn}
                    </p>
                  ))}
                </details>
              </td>
              <td className="px-3 py-2 text-right">
                {Number(ln.gross_need).toFixed(2)} {ln.need_unit}
              </td>
              <td className="px-3 py-2 text-right font-semibold text-content-primary">
                {ln.packs} {ln.pack_unit}
              </td>
              <td className="px-3 py-2 text-right text-content-tertiary">
                {Number(ln.surplus_qty).toFixed(2)} {ln.need_unit}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RollResult({ plan }: { plan: WithAssembly<RollPlan> }) {
  const { t } = useTranslation();
  return (
    <>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4" data-testid="roll-stats">
        <Stat label={t('takeoff_materials.rolls_to_order', { defaultValue: 'Rolls to order' })} value={String(plan.rolls)} />
        <Stat label={t('takeoff_materials.strips', { defaultValue: 'Strips' })} value={String(plan.strip_count)} hint={`${plan.direction_deg.toFixed(0)}°`} />
        <Stat label={t('takeoff_materials.seams', { defaultValue: 'Seam length' })} value={`${plan.seam_length.toFixed(1)} m`} />
        <Stat label={t('takeoff_materials.waste', { defaultValue: 'Waste' })} value={`${plan.waste_pct.toFixed(1)} %`} />
      </div>
      {plan.sliver_strips > 0 && (
        <p className="text-sm text-semantic-warning" role="status">
          {t('takeoff_materials.slivers', { defaultValue: 'A narrow strip remains at one edge; consider changing the roll direction.' })}
        </p>
      )}
      <LayoutPreview kind="rolls" plan={plan} label={plan.trace} />
      <Legend items={[['bg-oe-blue/30', t('takeoff_materials.legend_strip', { defaultValue: 'Roll strip' })], ['bg-semantic-error', t('takeoff_materials.legend_seam', { defaultValue: 'Seam' })]]} />
      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full text-sm tabular-nums" data-testid="cut-list">
          <thead className="bg-surface-secondary/50 text-left text-2xs uppercase tracking-wide text-content-tertiary">
            <tr>
              <th className="px-3 py-2">{t('takeoff_materials.roll', { defaultValue: 'Roll' })}</th>
              <th>{t('takeoff_materials.strip', { defaultValue: 'Strip' })}</th>
              <th className="text-right">{t('takeoff_materials.from', { defaultValue: 'From' })}</th>
              <th className="px-3 text-right">{t('takeoff_materials.cut', { defaultValue: 'Cut' })}</th>
            </tr>
          </thead>
          <tbody>
            {plan.cut_list.map((c, i) => (
              <tr key={i} className="border-t border-border/60">
                <td className="px-3 py-1.5">{c.roll}</td>
                <td>
                  {c.strip}
                  {c.part > 1 ? `.${c.part}` : ''}
                </td>
                <td className="text-right">{c.start.toFixed(2)} m</td>
                <td className="px-3 text-right">{c.length.toFixed(2)} m</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function SheetResult({ plan }: { plan: WithAssembly<SheetPlan> }) {
  const { t } = useTranslation();
  return (
    <>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4" data-testid="sheet-stats">
        <Stat label={t('takeoff_materials.boxes', { defaultValue: 'Boxes to order' })} value={String(plan.boxes)} hint={`${plan.units_with_reserve} ${t('takeoff_materials.units', { defaultValue: 'units' })}`} />
        <Stat label={t('takeoff_materials.whole', { defaultValue: 'Whole units' })} value={String(plan.whole_units)} />
        <Stat label={t('takeoff_materials.cuts', { defaultValue: 'Cut pieces' })} value={String(plan.cut_pieces_count)} />
        <Stat label={t('takeoff_materials.waste', { defaultValue: 'Waste' })} value={`${plan.waste_pct.toFixed(1)} %`} />
      </div>
      <LayoutPreview kind="sheets" plan={plan} label={plan.trace} />
      <Legend items={[['bg-semantic-warning/50', t('takeoff_materials.legend_new', { defaultValue: 'Cut from a new unit' })], ['bg-semantic-success/50', t('takeoff_materials.legend_offcut', { defaultValue: 'Cut from an offcut' })]]} />
      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full text-sm tabular-nums" data-testid="cut-list">
          <thead className="bg-surface-secondary/50 text-left text-2xs uppercase tracking-wide text-content-tertiary">
            <tr>
              <th className="px-3 py-2">{t('takeoff_materials.size', { defaultValue: 'Size' })}</th>
              <th className="text-right">{t('takeoff_materials.count', { defaultValue: 'Count' })}</th>
              <th className="px-3 text-right">{t('takeoff_materials.source', { defaultValue: 'From' })}</th>
            </tr>
          </thead>
          <tbody>
            {plan.cut_list.map((c, i) => (
              <tr key={i} className="border-t border-border/60">
                <td className="px-3 py-1.5">
                  {(c.width * 1000).toFixed(0)} × {(c.height * 1000).toFixed(0)} mm
                </td>
                <td className="text-right">{c.count}</td>
                <td className="px-3 text-right">{c.source === 'offcut' ? t('takeoff_materials.offcut', { defaultValue: 'offcut' }) : t('takeoff_materials.new_unit', { defaultValue: 'new unit' })}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function Legend({ items }: { items: [string, string][] }) {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-2xs text-content-tertiary">
      {items.map(([cls, label]) => (
        <li key={label} className="inline-flex items-center gap-1.5">
          <span className={`inline-block h-2.5 w-2.5 rounded-sm ${cls}`} aria-hidden />
          {label}
        </li>
      ))}
    </ul>
  );
}
