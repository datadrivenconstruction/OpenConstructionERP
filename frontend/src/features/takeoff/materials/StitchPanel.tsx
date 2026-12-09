// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Join plan sheets split at match lines into one takeoff space. The estimator
 * picks the sheets in order and names the seam side on each; the server aligns
 * them by the linework along the seam and says, per seam, whether it could
 * verify the result. A seam it could not verify is shown as such, never as ok,
 * and can be placed by hand and re-checked.
 */

import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/shared/ui/Button';
import { fmtList } from '@/shared/lib/formatters';
import { useMutation } from '@tanstack/react-query';
import { AlertTriangle, CheckCircle2, XCircle } from 'lucide-react';
import { SeamPreview } from './SeamPreview';
import { trimToSeamEdges } from './region';
import { stitchSheets, type SeamCheck, type Side, type StitchJoinIn, type StitchResult, type StitchSheetIn } from './materialsApi';
import { formatFixedDigits } from '../lib/measurement-format';

export interface StitchSheetSource {
  id: string;
  label: string;
  width: number;
  height: number;
  /** Metres per sheet unit. */
  scale: number;
  /** Vector linework of the sheet, or null when none could be read. */
  loadSegments: () => Promise<{ x1: number; y1: number; x2: number; y2: number }[] | null>;
}

const SIDES: Side[] = ['left', 'right', 'top', 'bottom'];
interface JoinCfg {
  aSide: Side;
  bSide: Side;
  mode: 'abut' | 'overlap';
  overlap: string;
  manual: string;
}
const defaultJoin = (): JoinCfg => ({ aSide: 'right', bSide: 'left', mode: 'abut', overlap: '0', manual: '' });

const STATUS = {
  verified: { Icon: CheckCircle2, cls: 'text-semantic-success border-semantic-success/40 bg-semantic-success/10' },
  unverified: { Icon: AlertTriangle, cls: 'text-semantic-warning border-semantic-warning/40 bg-semantic-warning/10' },
  failed: { Icon: XCircle, cls: 'text-semantic-error border-semantic-error/40 bg-semantic-error/10' },
} as const;

export function StitchPanel({ sheets, projectId }: { sheets: StitchSheetSource[]; projectId?: string }) {
  const { t } = useTranslation();
  const [picked, setPicked] = useState<string[]>([]);
  const [cfg, setCfg] = useState<Record<number, JoinCfg>>({});
  const toggle = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  const byId = useMemo(() => new Map(sheets.map((s) => [s.id, s])), [sheets]);
  const joinCfg = (i: number) => cfg[i] ?? defaultJoin();
  const setJoin = (i: number, patch: Partial<JoinCfg>) => setCfg((c) => ({ ...c, [i]: { ...joinCfg(i), ...patch } }));

  const run = useMutation({
    mutationFn: async (manualFor?: { index: number; metres: number }) => {
      const used = picked.map((id) => byId.get(id)!).filter(Boolean);
      const joins: StitchJoinIn[] = used.slice(1).map((b, i) => {
        const c = joinCfg(i);
        const man = manualFor?.index === i ? manualFor.metres : c.manual.trim() !== '' && Number.isFinite(Number(c.manual)) ? Number(c.manual) : null;
        return { a: used[i]!.id, a_side: c.aSide, b: b.id, b_side: c.bSide, mode: c.mode, overlap_m: c.mode === 'overlap' ? Number(c.overlap) || 0 : 0, manual_along_m: man };
      });
      const payloadSheets: StitchSheetIn[] = [];
      for (const s of used) {
        const segs = (await s.loadSegments()) ?? [];
        const sides = joins.flatMap((j) => [j.a === s.id ? j.a_side : null, j.b === s.id ? j.b_side : null]).filter(Boolean) as Side[];
        payloadSheets.push({ id: s.id, width: s.width, height: s.height, scale: s.scale, segments: trimToSeamEdges(segs, s.width, s.height, sides) });
      }
      const res = await stitchSheets({ project_id: projectId, sheets: payloadSheets, joins });
      return { res, sheets: payloadSheets };
    },
  });
  const data = run.data;
  const labels = useMemo(() => Object.fromEntries(sheets.map((s) => [s.id, s.label])), [sheets]);
  const err = run.error as { message?: string } | null;

  return (
    <section className="grid gap-6 lg:grid-cols-[320px_minmax(0,1fr)]" aria-label={t('takeoff_materials.stitch_title', { defaultValue: 'Join sheets' })} data-testid="stitch-panel">
      <div className="space-y-4">
        <fieldset className="space-y-1.5">
          <legend className="mb-1 text-sm font-medium text-content-primary">{t('takeoff_materials.stitch_pick', { defaultValue: 'Sheets, in order' })}</legend>
          {sheets.length === 0 && (
            <p className="text-sm text-content-tertiary" data-testid="stitch-no-sheets">
              {t('takeoff_materials.stitch_none', { defaultValue: 'Open a document with more than one sheet to join them.' })}
            </p>
          )}
          {sheets.map((s) => {
            const idx = picked.indexOf(s.id);
            return (
              <label key={s.id} className="flex cursor-pointer items-center gap-2 rounded-md border border-border px-2.5 py-1.5 text-sm hover:bg-surface-secondary/60 has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-oe-blue">
                <input type="checkbox" checked={idx >= 0} onChange={() => toggle(s.id)} />
                <span className="flex-1 truncate text-content-primary">{s.label}</span>
                {idx >= 0 && <span className="rounded-full bg-oe-blue px-1.5 text-2xs font-semibold text-white tabular-nums">{idx + 1}</span>}
              </label>
            );
          })}
        </fieldset>

        {picked.slice(1).map((id, i) => {
          const c = joinCfg(i);
          return (
            <div key={id} className="space-y-2 rounded-lg border border-border p-3" data-testid={`join-cfg-${i}`}>
              <div className="text-sm font-medium text-content-primary">
                {byId.get(picked[i] ?? '')?.label} → {byId.get(id)?.label}
              </div>
              <div className="grid grid-cols-2 gap-2 text-sm">
                <SideSelect label={t('takeoff_materials.side_a', { defaultValue: 'First sheet edge' })} value={c.aSide} onChange={(v) => setJoin(i, { aSide: v })} />
                <SideSelect label={t('takeoff_materials.side_b', { defaultValue: 'Next sheet edge' })} value={c.bSide} onChange={(v) => setJoin(i, { bSide: v })} />
              </div>
              <label className="flex items-center gap-2 text-sm text-content-secondary">
                <input type="checkbox" checked={c.mode === 'overlap'} onChange={(e) => setJoin(i, { mode: e.target.checked ? 'overlap' : 'abut' })} />
                {t('takeoff_materials.sheets_overlap', { defaultValue: 'The sheets overlap at the match line' })}
              </label>
              {c.mode === 'overlap' && (
                <div className="flex items-center justify-between gap-3 text-sm">
                  <label htmlFor={`ov-${i}`} className="text-content-secondary">
                    {t('takeoff_materials.overlap_by', { defaultValue: 'Overlap by' })}
                  </label>
                  <span className="flex items-center gap-1.5">
                    <input id={`ov-${i}`} inputMode="decimal" value={c.overlap} onChange={(e) => setJoin(i, { overlap: e.target.value })} className="oe-input oe-input-sm w-20 text-right tabular-nums" />
                    <span className="text-2xs text-content-tertiary">m</span>
                  </span>
                </div>
              )}
            </div>
          );
        })}

        <Button variant="primary" className="w-full" disabled={picked.length < 2 || run.isPending} onClick={() => run.mutate(undefined)} data-testid="stitch-run">
          {run.isPending ? t('takeoff_materials.stitching', { defaultValue: 'Reading seams' }) : t('takeoff_materials.stitch_run', { defaultValue: 'Join and check seams' })}
        </Button>
        {picked.length < 2 && sheets.length > 0 && <p className="text-sm text-content-tertiary">{t('takeoff_materials.stitch_need_two', { defaultValue: 'Pick at least two sheets.' })}</p>}
        {err && (
          <p role="alert" className="text-sm text-semantic-error" data-testid="stitch-error">
            {err.message ?? t('takeoff_materials.stitch_failed', { defaultValue: 'The sheets could not be joined.' })}
          </p>
        )}
      </div>

      <div aria-live="polite" className="min-w-0 space-y-4">
        {run.isPending && <div className="h-40 animate-pulse rounded-lg bg-surface-secondary" data-testid="stitch-loading" />}
        {!run.isPending && !data && !err && (
          <div className="flex h-40 items-center justify-center rounded-lg border border-dashed border-border text-sm text-content-tertiary" data-testid="stitch-idle">
            {t('takeoff_materials.stitch_idle', { defaultValue: 'Each seam is checked here.' })}
          </div>
        )}
        {!run.isPending && data && <StitchResultView result={data.res} sheets={data.sheets} labels={labels} onManual={(index, metres) => run.mutate({ index, metres })} />}
      </div>
    </section>
  );
}

function SideSelect({ label, value, onChange }: { label: string; value: Side; onChange: (v: Side) => void }) {
  const { t } = useTranslation();
  return (
    <label className="block">
      <span className="mb-0.5 block text-2xs text-content-tertiary">{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value as Side)} className="oe-input oe-input-sm w-full">
        {SIDES.map((s) => (
          <option key={s} value={s}>
            {t(`takeoff_materials.side_${s}`, { defaultValue: s })}
          </option>
        ))}
      </select>
    </label>
  );
}

function StitchResultView({ result, sheets, labels, onManual }: { result: StitchResult; sheets: StitchSheetIn[]; labels: Record<string, string>; onManual: (index: number, metres: number) => void }) {
  const { t } = useTranslation();
  const allOk = result.verified;
  return (
    <>
      <div className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-sm font-medium ${allOk ? STATUS.verified.cls : STATUS.unverified.cls}`} role="status" data-testid="stitch-summary">
        {allOk ? <CheckCircle2 size={16} aria-hidden /> : <AlertTriangle size={16} aria-hidden />}
        {allOk
          ? t('takeoff_materials.all_verified', { defaultValue: 'Every seam is verified. Measurements can run across these sheets.' })
          : t('takeoff_materials.not_all_verified', { defaultValue: 'Not every seam could be verified. Check the flagged seams before measuring across them.' })}
      </div>
      {result.unplaced.length > 0 && (
        <p className="text-sm text-semantic-warning" data-testid="stitch-unplaced">
          {t('takeoff_materials.unplaced', { defaultValue: 'Not joined: {{ids}}', ids: fmtList(result.unplaced.map((u) => labels[u] ?? u)) })}
        </p>
      )}
      {result.checks.map((c, i) => (
        <SeamCard key={`${c.a}-${c.b}`} check={c} index={i} result={result} sheets={sheets} labels={labels} onManual={onManual} />
      ))}
    </>
  );
}

function SeamCard({ check, index, result, sheets, labels, onManual }: { check: SeamCheck; index: number; result: StitchResult; sheets: StitchSheetIn[]; labels: Record<string, string>; onManual: (i: number, m: number) => void }) {
  const { t } = useTranslation();
  const [shift, setShift] = useState('0');
  const st = STATUS[check.status];
  const label = { verified: t('takeoff_materials.verified', { defaultValue: 'Verified' }), unverified: t('takeoff_materials.unverified', { defaultValue: 'Not verified' }), failed: t('takeoff_materials.failed_seam', { defaultValue: 'Does not line up' }) }[check.status];
  const shiftOk = shift.trim() !== '' && Number.isFinite(Number(shift));
  return (
    <article className="space-y-3 rounded-lg border border-border p-3" data-testid={`seam-${index}`} data-status={check.status}>
      <header className="flex flex-wrap items-center gap-2">
        <span className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-semibold ${st.cls}`} data-testid="seam-status">
          <st.Icon size={14} aria-hidden /> {label}
        </span>
        <span className="text-sm font-medium text-content-primary">
          {labels[check.a] ?? check.a} → {labels[check.b] ?? check.b}
        </span>
        {check.placed_by !== 'geometry' && (
          <span className="text-2xs text-content-tertiary">
            {check.placed_by === 'manual' ? t('takeoff_materials.placed_manual', { defaultValue: 'placed by hand' }) : t('takeoff_materials.placed_nominal', { defaultValue: 'placed by sheet edges' })}
          </span>
        )}
      </header>
      <p className="text-sm text-content-secondary" data-testid="seam-message">
        {t(`takeoff_materials.reason_${check.reason}`, { defaultValue: check.message })}
      </p>
      <SeamPreview sheets={sheets} poses={result.poses} check={check} label={`${labels[check.a] ?? check.a} → ${labels[check.b] ?? check.b}`} />
      <dl className="flex flex-wrap gap-x-6 gap-y-1 text-2xs text-content-tertiary tabular-nums">
        <div>
          <dt className="inline">{t('takeoff_materials.matches', { defaultValue: 'Matches' })}: </dt>
          <dd className="inline text-content-secondary">{check.matches}</dd>
        </div>
        <div>
          <dt className="inline">{t('takeoff_materials.coverage', { defaultValue: 'Explained' })}: </dt>
          <dd className="inline text-content-secondary">{Math.round(check.coverage * 100)} %</dd>
        </div>
        <div>
          <dt className="inline">{t('takeoff_materials.residual', { defaultValue: 'Residual' })}: </dt>
          <dd className="inline text-content-secondary">{formatFixedDigits((check.rms_m * 1000), 1)} mm</dd>
        </div>
      </dl>
      {check.status !== 'verified' && (
        <div className="space-y-2 border-t border-border/60 pt-3" data-testid="seam-manual">
          <p className="text-sm font-medium text-content-primary" data-testid="seam-next">
            {check.status === 'failed'
              ? t('takeoff_materials.next_failed', { defaultValue: 'Check that these are the right sheets and edges, or place the seam by hand.' })
              : t('takeoff_materials.next_unverified', { defaultValue: 'Pick the shift that looks right, or enter your own.' })}
          </p>
          {(check.candidates?.length ?? 0) > 0 && (
            <ul className="flex flex-wrap gap-1.5" aria-label={t('takeoff_materials.candidates', { defaultValue: 'Likely shifts along the seam' })}>
              {check.candidates!.map((c) => (
                <li key={c.along_m}>
                  <button
                    type="button"
                    onClick={() => {
                      setShift(String(c.along_m));
                      onManual(index, c.along_m);
                    }}
                    className="rounded-full border border-border bg-surface-primary px-2.5 py-1 text-xs tabular-nums text-content-primary transition-colors hover:bg-surface-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
                    data-testid="seam-candidate"
                  >
                    {`${c.along_m > 0 ? '+' : ''}${formatFixedDigits(c.along_m, 2)} m`}
                    <span className="ml-1.5 text-content-tertiary">{t('takeoff_materials.candidate_matches', { defaultValue: '{{n}} matches', n: c.matches })}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          <div className="flex flex-wrap items-end gap-2">
            <label className="text-sm text-content-secondary">
              <span className="mb-0.5 block text-2xs text-content-tertiary">{t('takeoff_materials.manual_shift', { defaultValue: 'Shift along the seam (m)' })}</span>
              <input inputMode="decimal" value={shift} onChange={(e) => setShift(e.target.value)} className="oe-input oe-input-sm w-28 text-right tabular-nums" />
            </label>
            <Button variant="secondary" size="sm" disabled={!shiftOk} onClick={() => onManual(index, Number(shift))} data-testid="seam-manual-run">
              {t('takeoff_materials.manual_check', { defaultValue: 'Place and check' })}
            </Button>
          </div>
        </div>
      )}
    </article>
  );
}
