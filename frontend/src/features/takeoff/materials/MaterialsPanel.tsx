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
import { Button } from '@/shared/ui/Button';
import { useMutation, useQuery } from '@tanstack/react-query';
import { AlertTriangle, Check, FileSpreadsheet, Info, RotateCw } from 'lucide-react';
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
import { formatFixedDigits } from '../lib/measurement-format';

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
  const [minW, setMinW] = useState(() => ({ m: '0.3', mm: '300', cm: '30', ft: '1', in: '12' })[region?.lengthUnit ?? 'm']);
  const [uw, setUw] = useState('0.6');
  const [uh, setUh] = useState('0.3');
  const [gap, setGap] = useState('0.003');
  const [reserve, setReserve] = useState('5');
  const [running, setRunning] = useState(true);
  const [dir, setDir] = useState<'auto' | '0' | '90'>('auto');
  const code = useState(() => `TKM-${Date.now().toString(36).toUpperCase()}`)[0];

  const presets = useQuery({ queryKey: ['takeoff-material-presets'], queryFn: listPresets, staleTime: Infinity });
  const usable = (presets.data?.presets ?? []).filter((p) => !base || p.basis === base.basis);
  const chosen = preset || usable[0]?.key || '';
  const lu = region?.lengthUnit ?? 'm';

  const order = useMutation({
    mutationFn: () =>
      orderQuantities({ project_id: projectId, base_qty: base?.qty, base_unit: base?.unit, preset: chosen, assembly_code: code, assembly_name: usable.find((p) => p.key === chosen)?.label }),
  });
  const rollBody = (d: number | null) => ({ project_id: projectId, length_unit: lu, polygon: region?.polygon, roll: { width: num(w), length: num(l), overlap: num(lap), min_strip_width: num(minW) }, direction_deg: d, assembly_code: code, description: t('takeoff_materials.rolls', { defaultValue: 'Roll goods' }) });
  const dirValue = dir === 'auto' ? null : Number(dir);
  const rolls = useMutation({ mutationFn: (d?: number | null) => planRolls(rollBody(d === undefined ? dirValue : d)) });
  const altDir = rolls.data ? (rolls.data.direction_deg + 90) % 180 : null;
  const alt = useQuery({
    queryKey: ['takeoff-roll-alt', rollBody(altDir).polygon, w, l, lap, minW, lu, altDir],
    queryFn: () => planRolls(rollBody(altDir)),
    enabled: mode === 'rolls' && !!rolls.data && rolls.data.sliver_strips > 0 && !!region,
    staleTime: 60_000,
  });
  const rotate = () => {
    if (altDir == null) return;
    setDir(altDir === 0 ? '0' : '90');
    rolls.mutate(altDir);
  };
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
      : !!region && (mode === 'rolls' ? ok(w, l, lap, minW) && num(w) > 0 && num(l) > 0 : ok(uw, uh, gap, reserve) && num(uw) > 0 && num(uh) > 0);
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
              <span className="font-semibold tabular-nums text-content-primary">{base ? `${formatFixedDigits(base.qty, 2)} ${base.unit}` : '—'}</span>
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
            <Field id="mat-minw" label={t('takeoff_materials.min_strip', { defaultValue: 'Narrowest strip' })} value={minW} onChange={setMinW} suffix={lu} />
            <div className="flex items-center justify-between gap-3">
              <label htmlFor="mat-dir" className="text-sm text-content-secondary">
                {t('takeoff_materials.direction', { defaultValue: 'Roll direction' })}
              </label>
              <select id="mat-dir" value={dir} onChange={(e) => setDir(e.target.value as 'auto' | '0' | '90')} className="oe-input oe-input-sm w-[8.5rem]">
                <option value="auto">{t('takeoff_materials.direction_auto', { defaultValue: 'Best fit' })}</option>
                <option value="0">{t('takeoff_materials.direction_along', { defaultValue: 'Along {{deg}}°', deg: 0 })}</option>
                <option value="90">{t('takeoff_materials.direction_along', { defaultValue: 'Along {{deg}}°', deg: 90 })}</option>
              </select>
            </div>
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

        <Button variant="primary" className="w-full" disabled={!ready || run.isPending} onClick={() => run.mutate()} data-testid="materials-run">
          {run.isPending
            ? t('takeoff_materials.optimising', { defaultValue: 'Working it out' })
            : mode === 'supporting'
              ? t('takeoff_materials.calculate', { defaultValue: 'Calculate order' })
              : t('takeoff_materials.optimise', { defaultValue: 'Optimise layout' })}
        </Button>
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
        {!run.isPending && mode === 'rolls' && rolls.data && <RollResult plan={rolls.data} unit={lu} rollLength={num(l)} rollWidth={num(w)} alt={alt.data ?? null} onRotate={rotate} />}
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
      <div className="min-w-[12rem] flex-1 basis-full text-sm text-content-secondary sm:basis-0">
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
          {add.isSuccess ? (
            <span role="status" className="inline-flex items-center gap-1.5 rounded-full border border-semantic-success/40 bg-semantic-success/10 px-3 py-1 text-sm font-medium text-semantic-success" data-testid="bill-added">
              <Check size={14} aria-hidden /> {t('takeoff_materials.added', { defaultValue: 'Added' })}
            </span>
          ) : (
            <Button variant="primary" size="sm" disabled={!target || add.isPending} onClick={() => add.mutate()} data-testid="bill-add">
              {t('takeoff_materials.add_to_bill', { defaultValue: 'Add to bill' })}
            </Button>
          )}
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

function Stat({ label, value, unit, hint, info }: { label: string; value: string; unit?: string; hint?: string; info?: string }) {
  return (
    <div className="flex min-h-[5.25rem] flex-col rounded-lg border border-border px-3 py-2">
      <div className="flex items-center gap-1 text-2xs uppercase tracking-wide text-content-tertiary">
        {label}
        {info && (
          <span title={info} aria-label={info} tabIndex={0} role="img" className="inline-flex cursor-help rounded text-content-tertiary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue" data-testid="stat-info">
            <Info size={12} aria-hidden />
          </span>
        )}
      </div>
      <div className="mt-0.5 flex items-baseline gap-1 tabular-nums">
        <span className="text-xl font-semibold text-content-primary">{value}</span>
        {unit && <span className="text-sm text-content-tertiary">{unit}</span>}
      </div>
      <div className="mt-auto text-2xs text-content-tertiary">{hint ?? '\u00a0'}</div>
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
                {formatFixedDigits(Number(ln.gross_need), 2)} {ln.need_unit}
              </td>
              <td className="px-3 py-2 text-right font-semibold text-content-primary">
                {ln.packs} {ln.pack_unit}
              </td>
              <td className="px-3 py-2 text-right text-content-tertiary">
                {formatFixedDigits(Number(ln.surplus_qty), 2)} {ln.need_unit}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Waste of the material that is cut: strip area laid out minus the net area, over the net area. The rest of each roll is shown apart. */
export const cutWastePct = (p: RollPlan, rollWidth: number) => (p.net_area > 0 ? Math.max(0, ((p.cut_length_total * rollWidth - p.net_area) / p.net_area) * 100) : 0);

/**
 * Pieces cut from a roll's remainder out of strip order: a later strip fills the end of an earlier roll while a
 * lower-numbered strip had to start a further roll. Consecutive cuts from one roll are not reuse.
 */
export function reusedPieces(cuts: RollPlan['cut_list']): Set<RollPlan['cut_list'][number]> {
  const out = new Set<RollPlan['cut_list'][number]>();
  for (const c of cuts) if (c.start > 1e-9 && cuts.some((o) => o.roll > c.roll && o.strip < c.strip)) out.add(c);
  return out;
}

const nf = (n: number, d = 1, lang?: string) => new Intl.NumberFormat(lang, { minimumFractionDigits: d, maximumFractionDigits: d }).format(n);

function RollResult({ plan, unit, rollLength, rollWidth, alt, onRotate }: { plan: WithAssembly<RollPlan>; unit: string; rollLength: number; rollWidth: number; alt: RollPlan | null; onRotate: () => void }) {
  const { t, i18n } = useTranslation();
  const f = (n: number, d = 1) => nf(n, d, i18n.language);
  const reused = reusedPieces(plan.cut_list);
  const groups = new Map<number, RollPlan['cut_list']>();
  for (const c of plan.cut_list) groups.set(c.roll, [...(groups.get(c.roll) ?? []), c]);
  const waste = cutWastePct(plan, rollWidth);
  const altWaste = alt ? cutWastePct(alt, rollWidth) : 0;
  const delta = alt ? altWaste - waste : null;
  return (
    <>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4" data-testid="roll-stats">
        <Stat label={t('takeoff_materials.rolls_to_order', { defaultValue: 'Rolls to order' })} value={String(plan.rolls)} hint={t('takeoff_materials.rolls_of', { defaultValue: 'of {{len}} {{unit}} each', len: f(rollLength, 0), unit })} />
        <Stat label={t('takeoff_materials.strips', { defaultValue: 'Strips' })} value={String(plan.strip_count)} hint={t('takeoff_materials.strips_hint', { defaultValue: '{{w}} {{unit}} wide, along {{deg}}°', w: f(rollWidth, 2), unit, deg: f(plan.direction_deg, 0) })} />
        <Stat label={t('takeoff_materials.seams', { defaultValue: 'Seam length' })} value={f(plan.seam_length)} unit={unit} hint={t('takeoff_materials.seam_count', { defaultValue: '{{n}} seams', n: plan.seams.length })} />
        <Stat
          label={t('takeoff_materials.waste', { defaultValue: 'Waste' })}
          value={f(waste)}
          unit="%"
          hint={t('takeoff_materials.waste_hint', { defaultValue: '{{a}} {{unit}} of roll left over', a: f(plan.offcuts.reduce((a, b) => a + b, 0), 1), unit })}
          info={t('takeoff_materials.waste_formula', { defaultValue: 'Waste = (cut strip area − net area) ÷ net area. The unused rest of each roll is not counted.' })}
        />
      </div>
      {plan.sliver_strips > 0 && (
        <div className="flex flex-wrap items-center gap-3 rounded-lg border border-semantic-warning/40 bg-semantic-warning/10 p-3" role="status" data-testid="sliver-callout">
          <AlertTriangle size={18} className="shrink-0 text-semantic-warning" aria-hidden />
          <div className="min-w-[14rem] flex-1 text-sm text-content-primary">
            <p className="font-medium">{t('takeoff_materials.sliver_title', { defaultValue: 'A narrow strip remains at one edge' })}</p>
            <p className="text-content-secondary" data-testid="sliver-delta">
              {alt && delta != null
                ? t('takeoff_materials.sliver_delta', { defaultValue: 'Rotating the rolls by 90° changes waste from {{from}} % to {{to}} % ({{delta}} points).', from: f(waste), to: f(altWaste), delta: `${delta > 0 ? '+' : '−'}${f(Math.abs(delta))}` })
                : t('takeoff_materials.sliver_checking', { defaultValue: 'Checking the other direction.' })}
            </p>
          </div>
          <Button variant="secondary" size="sm" onClick={onRotate} disabled={!alt} icon={<RotateCw size={14} aria-hidden />} data-testid="rotate-90">
            {t('takeoff_materials.rotate', { defaultValue: 'Rotate 90°' })}
          </Button>
        </div>
      )}
      <LayoutPreview kind="rolls" plan={plan} label={plan.trace} unit={unit} />
      <Legend items={[['bg-oe-blue/25', t('takeoff_materials.legend_strip', { defaultValue: 'Roll strip' })], ['bg-content-secondary !h-px !w-3', t('takeoff_materials.legend_seam', { defaultValue: 'Seam' })]]} />
      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full text-sm tabular-nums" data-testid="cut-list">
          <thead className="bg-surface-secondary/50 text-left text-2xs uppercase tracking-wide text-content-tertiary">
            <tr>
              <th className="px-3 py-2">{t('takeoff_materials.strip', { defaultValue: 'Strip' })}</th>
              <th className="text-right">{t('takeoff_materials.from', { defaultValue: 'From' })}</th>
              <th className="text-right">{t('takeoff_materials.cut', { defaultValue: 'Cut' })}</th>
              <th className="px-3" />
            </tr>
          </thead>
          {[...groups.entries()].map(([roll, rows]) => (
            <tbody key={roll} data-testid={`cut-roll-${roll}`}>
              <tr className="bg-surface-secondary/30 text-xs font-medium text-content-secondary">
                <th colSpan={4} className="px-3 py-1.5 text-left">
                  {t('takeoff_materials.roll_n', { defaultValue: 'Roll {{n}}', n: roll })}
                  <span className="ml-2 font-normal text-content-tertiary">
                    {t('takeoff_materials.roll_left', { defaultValue: '{{len}} {{unit}} left on the roll', len: f(Math.max(0, rollLength - rows.reduce((a, c) => a + c.length, 0)), 2), unit })}
                  </span>
                </th>
              </tr>
              {rows.map((c, i) => (
                <tr key={i} className="border-t border-border/60" data-testid="cut-row">
                  <td className="px-3 py-1.5">
                    {c.strip}
                    {c.part > 1 ? `.${c.part}` : ''}
                  </td>
                  <td className="text-right">{f(c.start, 2)} {unit}</td>
                  <td className="text-right">{f(c.length, 2)} {unit}</td>
                  <td className="px-3 text-right text-2xs text-content-tertiary">{reused.has(c) ? t('takeoff_materials.from_leftover', { defaultValue: 'from leftover' }) : ''}</td>
                </tr>
              ))}
            </tbody>
          ))}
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
        <Stat label={t('takeoff_materials.waste', { defaultValue: 'Waste' })} value={`${formatFixedDigits(plan.waste_pct, 1)} %`} />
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
                  {formatFixedDigits((c.width * 1000), 0)} × {formatFixedDigits((c.height * 1000), 0)} mm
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
