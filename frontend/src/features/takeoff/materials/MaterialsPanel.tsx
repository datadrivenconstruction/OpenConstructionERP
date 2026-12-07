// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Order-quantity panel for one measured region: roll goods or sheet goods.
 * Inputs on the left, the layout preview and the figures that will be ordered
 * on the right. Every number comes from the server layout; nothing is guessed
 * client-side, and a failed request shows its reason instead of stale figures.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation } from '@tanstack/react-query';
import { LayoutPreview } from './LayoutPreview';
import { planRolls, planSheets, type Pt, type RollPlan, type SheetPlan } from './materialsApi';

type Mode = 'rolls' | 'sheets';

function Field({ id, label, value, onChange, suffix }: { id: string; label: string; value: string; onChange: (v: string) => void; suffix?: string }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <label htmlFor={id} className="text-sm text-content-secondary">
        {label}
      </label>
      <span className="flex items-center gap-1.5">
        <input id={id} inputMode="decimal" value={value} onChange={(e) => onChange(e.target.value)} className="oe-input oe-input-sm w-24 text-right tabular-nums" />
        {suffix && <span className="w-6 text-2xs text-content-tertiary">{suffix}</span>}
      </span>
    </div>
  );
}

const num = (v: string) => Number(v.replace(',', '.'));
const valid = (...vs: string[]) => vs.every((v) => v.trim() !== '' && Number.isFinite(num(v)) && num(v) >= 0);

export function MaterialsPanel({ polygon, projectId }: { polygon: Pt[]; projectId?: string }) {
  const { t } = useTranslation();
  const [mode, setMode] = useState<Mode>('rolls');
  const [w, setW] = useState('1.83');
  const [l, setL] = useState('25');
  const [lap, setLap] = useState('0');
  const [uw, setUw] = useState('0.6');
  const [uh, setUh] = useState('0.3');
  const [gap, setGap] = useState('0.003');
  const [reserve, setReserve] = useState('5');
  const [running, setRunning] = useState(true);

  const rolls = useMutation({
    mutationFn: () =>
      planRolls({ project_id: projectId, polygon, roll: { width: num(w), length: num(l), overlap: num(lap) }, direction_deg: null }),
  });
  const sheets = useMutation({
    mutationFn: () =>
      planSheets({
        project_id: projectId,
        polygon,
        unit: { width: num(uw), height: num(uh), gap: num(gap), waste_pct: num(reserve), pattern: running ? 'running' : 'grid', min_cut: 0.05 },
        angle_deg: null,
      }),
  });
  const run = mode === 'rolls' ? rolls : sheets;
  const ready = polygon.length >= 3 && (mode === 'rolls' ? valid(w, l, lap) && num(w) > 0 && num(l) > 0 : valid(uw, uh, gap, reserve) && num(uw) > 0 && num(uh) > 0);
  const err = run.error as { message?: string } | null;

  return (
    <section className="grid gap-6 lg:grid-cols-[320px_1fr]" aria-label={t('takeoff_materials.title', { defaultValue: 'Order quantities' })}>
      <div className="space-y-4">
        <div role="tablist" className="inline-flex rounded-lg border border-border p-0.5">
          {(['rolls', 'sheets'] as const).map((m) => (
            <button
              key={m}
              role="tab"
              aria-selected={mode === m}
              onClick={() => setMode(m)}
              className={`rounded-md px-3 py-1.5 text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue ${mode === m ? 'bg-oe-blue text-white' : 'text-content-secondary hover:text-content-primary'}`}
            >
              {m === 'rolls' ? t('takeoff_materials.rolls', { defaultValue: 'Roll goods' }) : t('takeoff_materials.sheets', { defaultValue: 'Tiles and boards' })}
            </button>
          ))}
        </div>
        {mode === 'rolls' ? (
          <div className="space-y-2.5">
            <Field id="mat-w" label={t('takeoff_materials.roll_width', { defaultValue: 'Roll width' })} value={w} onChange={setW} suffix="m" />
            <Field id="mat-l" label={t('takeoff_materials.roll_length', { defaultValue: 'Roll length' })} value={l} onChange={setL} suffix="m" />
            <Field id="mat-lap" label={t('takeoff_materials.overlap', { defaultValue: 'Seam overlap' })} value={lap} onChange={setLap} suffix="m" />
          </div>
        ) : (
          <div className="space-y-2.5">
            <Field id="mat-uw" label={t('takeoff_materials.unit_width', { defaultValue: 'Unit width' })} value={uw} onChange={setUw} suffix="m" />
            <Field id="mat-uh" label={t('takeoff_materials.unit_height', { defaultValue: 'Unit height' })} value={uh} onChange={setUh} suffix="m" />
            <Field id="mat-gap" label={t('takeoff_materials.gap', { defaultValue: 'Joint' })} value={gap} onChange={setGap} suffix="m" />
            <Field id="mat-res" label={t('takeoff_materials.reserve', { defaultValue: 'Breakage reserve' })} value={reserve} onChange={setReserve} suffix="%" />
            <label className="flex items-center gap-2 text-sm text-content-secondary">
              <input type="checkbox" checked={running} onChange={(e) => setRunning(e.target.checked)} />
              {t('takeoff_materials.running_bond', { defaultValue: 'Running bond' })}
            </label>
          </div>
        )}
        <button
          disabled={!ready || run.isPending}
          onClick={() => run.mutate()}
          className="oe-btn oe-btn-primary w-full focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue disabled:opacity-50"
        >
          {run.isPending ? t('takeoff_materials.optimising', { defaultValue: 'Optimising layout' }) : t('takeoff_materials.optimise', { defaultValue: 'Optimise layout' })}
        </button>
        {polygon.length < 3 && (
          <p className="text-sm text-content-tertiary" data-testid="materials-empty">
            {t('takeoff_materials.pick_region', { defaultValue: 'Select an area measurement to plan its materials.' })}
          </p>
        )}
        {err && (
          <p role="alert" className="text-sm text-semantic-error" data-testid="materials-error">
            {err.message ?? t('takeoff_materials.failed', { defaultValue: 'The layout could not be planned.' })}
          </p>
        )}
      </div>
      <div aria-live="polite" className="min-w-0 space-y-4">
        {mode === 'rolls' && rolls.data && <RollResult plan={rolls.data} />}
        {mode === 'sheets' && sheets.data && <SheetResult plan={sheets.data} />}
      </div>
    </section>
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

function RollResult({ plan }: { plan: RollPlan }) {
  const { t } = useTranslation();
  return (
    <>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4" data-testid="roll-stats">
        <Stat label={t('takeoff_materials.rolls_to_order', { defaultValue: 'Rolls to order' })} value={String(plan.rolls)} />
        <Stat label={t('takeoff_materials.strips', { defaultValue: 'Strips' })} value={String(plan.strip_count)} hint={`${plan.direction_deg.toFixed(0)}°`} />
        <Stat label={t('takeoff_materials.seams', { defaultValue: 'Seam length' })} value={`${plan.seam_length.toFixed(1)} m`} />
        <Stat label={t('takeoff_materials.waste', { defaultValue: 'Waste' })} value={`${plan.waste_pct.toFixed(1)} %`} />
      </div>
      <LayoutPreview kind="rolls" plan={plan} label={plan.trace} />
      <table className="w-full text-sm tabular-nums" data-testid="cut-list">
        <thead className="text-left text-2xs uppercase text-content-tertiary">
          <tr>
            <th className="py-1">{t('takeoff_materials.roll', { defaultValue: 'Roll' })}</th>
            <th>{t('takeoff_materials.strip', { defaultValue: 'Strip' })}</th>
            <th className="text-right">{t('takeoff_materials.from', { defaultValue: 'From' })}</th>
            <th className="text-right">{t('takeoff_materials.cut', { defaultValue: 'Cut' })}</th>
          </tr>
        </thead>
        <tbody>
          {plan.cut_list.map((c, i) => (
            <tr key={i} className="border-t border-border/60">
              <td className="py-1">{c.roll}</td>
              <td>{c.strip}{c.part > 1 ? `.${c.part}` : ''}</td>
              <td className="text-right">{c.start.toFixed(2)} m</td>
              <td className="text-right">{c.length.toFixed(2)} m</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

function SheetResult({ plan }: { plan: SheetPlan }) {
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
      <table className="w-full text-sm tabular-nums" data-testid="cut-list">
        <thead className="text-left text-2xs uppercase text-content-tertiary">
          <tr>
            <th className="py-1">{t('takeoff_materials.size', { defaultValue: 'Size' })}</th>
            <th className="text-right">{t('takeoff_materials.count', { defaultValue: 'Count' })}</th>
            <th className="text-right">{t('takeoff_materials.source', { defaultValue: 'From' })}</th>
          </tr>
        </thead>
        <tbody>
          {plan.cut_list.map((c, i) => (
            <tr key={i} className="border-t border-border/60">
              <td className="py-1">{(c.width * 1000).toFixed(0)} x {(c.height * 1000).toFixed(0)} mm</td>
              <td className="text-right">{c.count}</td>
              <td className="text-right">{c.source === 'offcut' ? t('takeoff_materials.offcut', { defaultValue: 'offcut' }) : t('takeoff_materials.new_unit', { defaultValue: 'new unit' })}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
