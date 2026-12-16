// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Admin editor for recognition profiles: classes, prompt, confidence bar, import and export. */
import { fmtList } from '@/shared/lib/formatters';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Download, Plus, Trash2, Upload, X } from 'lucide-react';
import { Button } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { aiTakeoffApi, type AiExtract, type AiGeometry, type AiProfile, type AiProfileClass } from './aiTakeoffApi';

const GEOMS: AiGeometry[] = ['area', 'length', 'count'];
const EXTRACTS: AiExtract[] = ['area', 'length', 'count', 'volume'];
/** Units a class may report in; empty follows the profile's unit system. */
export const CLASS_UNITS = ['', 'SF', 'SY', 'LF', 'CY', 'EA', 'm2', 'm', 'm3', 'pcs'];

export function synonymsToText(list: string[]): string {
  return list.join(', ');
}
export function textToSynonyms(text: string): string[] {
  return text.split(',').map((s) => s.trim()).filter(Boolean);
}
export function emptyClass(): AiProfileClass {
  return { key: '', label: '', geometry: 'area', unit: '', default_depth_m: null, synonyms: [], colour_hint: null, hatch_patterns: [], symbol: '', boq_section: '' };
}

/** Toggle one quantity kind in a profile's extract list, never leaving it empty. */
export function toggleExtract(list: AiExtract[] | undefined, kind: AiExtract): AiExtract[] {
  const cur = list ?? ['area', 'length', 'count'];
  const next = cur.includes(kind) ? cur.filter((k) => k !== kind) : [...cur, kind];
  return next.length ? next : cur;
}

export function AiProfilesDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const q = useQuery({ queryKey: ['ai-takeoff-profiles'], queryFn: aiTakeoffApi.profiles, enabled: open });
  const [sel, setSel] = useState<string>('landscape');
  const [draft, setDraft] = useState<AiProfile | null>(null);
  const file = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const found = q.data?.profiles.find((p) => p.key === sel);
    if (found) setDraft(structuredClone(found));
  }, [q.data, sel]);

  const done = () => void qc.invalidateQueries({ queryKey: ['ai-takeoff-profiles'] });
  const fail = (e: unknown) =>
    addToast({ type: 'error', title: t('takeoff_ai.action_failed', { defaultValue: 'That did not work' }), message: e instanceof Error ? e.message : '' });
  const save = useMutation({
    mutationFn: (p: AiProfile) => aiTakeoffApi.saveProfile(p),
    onSuccess: () => {
      addToast({ type: 'success', title: t('takeoff_ai.profile_saved', { defaultValue: 'Profile saved' }) });
      done();
    },
    onError: fail,
  });
  const reset = useMutation({ mutationFn: (key: string) => aiTakeoffApi.deleteProfile(key), onSuccess: done, onError: fail });
  const importer = useMutation({
    mutationFn: async (f: File) => aiTakeoffApi.importProfiles(JSON.parse(await f.text())),
    onSuccess: (r) => {
      addToast({
        type: Object.keys(r.rejected).length ? 'warning' : 'success',
        title: t('takeoff_ai.import_done', { defaultValue: '{{n}} profiles imported', n: r.imported.length }),
        message: Object.keys(r.rejected).length
          ? t('takeoff_ai.import_rejected', { defaultValue: 'Not imported: {{keys}}', keys: fmtList(Object.keys(r.rejected)) })
          : '',
      });
      done();
    },
    onError: fail,
  });

  const exportAll = async () => {
    const doc = await aiTakeoffApi.exportProfiles();
    const url = URL.createObjectURL(new Blob([JSON.stringify(doc, null, 2)], { type: 'application/json' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = 'takeoff-recognition-profiles.json';
    a.click();
    URL.revokeObjectURL(url);
  };

  if (!open) return null;
  const setClass = (i: number, patch: Partial<AiProfileClass>) =>
    setDraft((d) => (d ? { ...d, classes: d.classes.map((c, j) => (j === i ? { ...c, ...patch } : c)) } : d));

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" role="dialog" aria-modal="true" aria-label={t('takeoff_ai.profiles', { defaultValue: 'Recognition profiles' })} data-testid="ai-profiles-dialog">
      <div className="flex max-h-[90vh] w-full max-w-5xl flex-col rounded-lg border border-border bg-surface-elevated shadow-2xl">
        <header className="flex items-center gap-2 border-b border-border px-4 py-3">
          <h2 className="flex-1 text-sm font-semibold">{t('takeoff_ai.profiles', { defaultValue: 'Recognition profiles' })}</h2>
          <Button size="sm" variant="secondary" onClick={() => void exportAll()}>
            <Download size={13} />
            {t('takeoff_ai.export', { defaultValue: 'Export JSON' })}
          </Button>
          <Button size="sm" variant="secondary" onClick={() => file.current?.click()}>
            <Upload size={13} />
            {t('takeoff_ai.import', { defaultValue: 'Import JSON' })}
          </Button>
          <input ref={file} type="file" accept="application/json" hidden onChange={(e) => e.target.files?.[0] && importer.mutate(e.target.files[0])} />
          <button type="button" onClick={onClose} aria-label={t('common.close', { defaultValue: 'Close' })} className="rounded p-1 hover:bg-surface-secondary">
            <X size={15} />
          </button>
        </header>
        <div className="flex min-h-0 flex-1">
          <nav className="w-44 shrink-0 space-y-0.5 overflow-y-auto border-r border-border p-2">
            {(q.data?.profiles ?? []).map((p) => (
              <button key={p.key} type="button" onClick={() => setSel(p.key)} aria-current={sel === p.key} className={`block w-full rounded px-2 py-1 text-left text-sm ${sel === p.key ? 'bg-oe-blue text-white' : 'hover:bg-surface-secondary'}`}>
                {p.name}
                <span className="block text-2xs opacity-70">{t(`takeoff_ai.origin_${p.origin ?? 'builtin'}`, { defaultValue: p.origin ?? 'builtin' })}</span>
              </button>
            ))}
            <button
              type="button"
              className="flex w-full items-center gap-1 rounded px-2 py-1 text-sm text-content-secondary hover:bg-surface-secondary"
              onClick={() => {
                const key = `custom_${Date.now().toString(36).slice(-5)}`;
                setSel(key);
                setDraft({ key, name: '', trade: '', prompt: '', legend_hints: [], min_confidence: 0.7, enabled: true, version: 1, classes: [emptyClass()] });
              }}
            >
              <Plus size={13} />
              {t('takeoff_ai.new_profile', { defaultValue: 'New profile' })}
            </button>
          </nav>
          {draft && (
            <div className="min-w-0 flex-1 space-y-3 overflow-y-auto p-4 text-sm">
              <label className="block text-2xs font-semibold text-content-tertiary">
                {t('takeoff_ai.profile_name', { defaultValue: 'Name' })}
                <input className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
              </label>
              <label className="block text-2xs font-semibold text-content-tertiary">
                {t('takeoff_ai.profile_prompt', { defaultValue: 'Instruction for the model' })}
                <textarea rows={3} className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" value={draft.prompt} onChange={(e) => setDraft({ ...draft, prompt: e.target.value })} />
              </label>
              <label className="block text-2xs font-semibold text-content-tertiary">
                {t('takeoff_ai.profile_min_conf', { defaultValue: 'Below this confidence an item is marked unsure' })} ({Math.round(draft.min_confidence * 100)} %)
                <input type="range" min={0} max={1} step={0.05} className="mt-1 w-full" value={draft.min_confidence} onChange={(e) => setDraft({ ...draft, min_confidence: Number(e.target.value) })} />
              </label>
              <label className="block text-2xs font-semibold text-content-tertiary">
                {t('takeoff_ai.profile_legend_hints', { defaultValue: 'Words that mark a legend or keynote block' })}
                <input className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" value={synonymsToText(draft.legend_hints)} onChange={(e) => setDraft({ ...draft, legend_hints: textToSynonyms(e.target.value) })} />
              </label>
              <div className="grid gap-2 sm:grid-cols-3" data-testid="ai-profile-options">
                <label className="block text-2xs font-semibold text-content-tertiary">
                  {t('takeoff_ai.profile_model', { defaultValue: 'Model (empty = AI takeoff setting)' })}
                  <input className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" value={draft.model ?? ''} onChange={(e) => setDraft({ ...draft, model: e.target.value })} />
                </label>
                <label className="block text-2xs font-semibold text-content-tertiary">
                  {t('takeoff_ai.profile_units', { defaultValue: 'Units' })}
                  <select className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" value={draft.unit_system ?? ''} onChange={(e) => setDraft({ ...draft, unit_system: e.target.value as AiProfile['unit_system'] })} data-testid="ai-profile-units">
                    <option value="">{t('takeoff_ai.units_project', { defaultValue: 'As the project' })}</option>
                    <option value="imperial">{t('takeoff_ai.units_imperial', { defaultValue: 'SF / LF / CY / EA' })}</option>
                    <option value="metric">{t('takeoff_ai.units_metric', { defaultValue: 'm2 / m / m3 / pcs' })}</option>
                  </select>
                </label>
                <label className="block text-2xs font-semibold text-content-tertiary">
                  {t('takeoff_ai.profile_min_area', { defaultValue: 'Ignore areas smaller than (m2)' })}
                  <input type="number" min={0} step={0.1} className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" value={draft.min_area_m2 ?? 0} onChange={(e) => setDraft({ ...draft, min_area_m2: Number(e.target.value) })} />
                </label>
                <label className="block text-2xs font-semibold text-content-tertiary">
                  {t('takeoff_ai.profile_boq_group', { defaultValue: 'Default BOQ section' })}
                  <input className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" value={draft.default_boq_group ?? ''} onChange={(e) => setDraft({ ...draft, default_boq_group: e.target.value })} />
                </label>
                <label className="block text-2xs font-semibold text-content-tertiary sm:col-span-2">
                  {t('takeoff_ai.profile_layers', { defaultValue: 'Layer and legend keywords' })}
                  <input className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" value={synonymsToText(draft.layer_keywords ?? [])} onChange={(e) => setDraft({ ...draft, layer_keywords: textToSynonyms(e.target.value) })} />
                </label>
                <label className="block text-2xs font-semibold text-content-tertiary sm:col-span-3">
                  {t('takeoff_ai.profile_ignore', { defaultValue: 'Leave out (hatch, layer or label words, e.g. existing)' })}
                  <input className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" value={synonymsToText(draft.ignore_patterns ?? [])} onChange={(e) => setDraft({ ...draft, ignore_patterns: textToSynonyms(e.target.value) })} data-testid="ai-profile-ignore" />
                </label>
                <div className="flex flex-wrap items-center gap-3 text-xs sm:col-span-3">
                  <span className="text-2xs font-semibold text-content-tertiary">{t('takeoff_ai.profile_extract', { defaultValue: 'Extract' })}</span>
                  {EXTRACTS.map((k) => (
                    <label key={k} className="flex items-center gap-1">
                      <input type="checkbox" checked={(draft.extract ?? ['area', 'length', 'count']).includes(k)} onChange={() => setDraft({ ...draft, extract: toggleExtract(draft.extract, k) })} />
                      {t(`takeoff_ai.extract_${k}`, { defaultValue: k })}
                    </label>
                  ))}
                  <label className="flex items-center gap-1">
                    <input type="checkbox" checked={draft.deductions ?? true} onChange={(e) => setDraft({ ...draft, deductions: e.target.checked })} />
                    {t('takeoff_ai.profile_deductions', { defaultValue: 'Deduct holes and openings' })}
                  </label>
                </div>
              </div>
              <div>
                <p className="mb-1 text-2xs font-semibold text-content-tertiary">{t('takeoff_ai.profile_classes', { defaultValue: 'Classes' })}</p>
                <table className="w-full text-xs">
                  <thead>
                    <tr className="text-left text-content-tertiary">
                      <th>{t('takeoff_ai.col_key', { defaultValue: 'Key' })}</th>
                      <th>{t('takeoff_ai.col_label', { defaultValue: 'Label' })}</th>
                      <th>{t('takeoff_ai.col_geometry', { defaultValue: 'Measures' })}</th>
                      <th>{t('takeoff_ai.col_depth', { defaultValue: 'Depth (m)' })}</th>
                      <th>{t('takeoff_ai.col_unit', { defaultValue: 'Unit' })}</th>
                      <th>{t('takeoff_ai.col_synonyms', { defaultValue: 'Legend words' })}</th>
                      <th>{t('takeoff_ai.col_hatch', { defaultValue: 'Hatch / colour' })}</th>
                      <th>{t('takeoff_ai.col_symbol', { defaultValue: 'Symbol' })}</th>
                      <th>{t('takeoff_ai.col_boq', { defaultValue: 'BOQ section' })}</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {draft.classes.map((c, i) => (
                      <tr key={i} data-testid="ai-class-row">
                        <td><input className="w-24 rounded border border-border px-1 py-0.5" value={c.key} onChange={(e) => setClass(i, { key: e.target.value })} /></td>
                        <td><input className="w-24 rounded border border-border px-1 py-0.5" value={c.label} onChange={(e) => setClass(i, { label: e.target.value })} /></td>
                        <td>
                          <select className="rounded border border-border px-1 py-0.5" value={c.geometry} onChange={(e) => setClass(i, { geometry: e.target.value as AiGeometry })}>
                            {GEOMS.map((g) => <option key={g} value={g}>{t(`takeoff_ai.geom_${g}`, { defaultValue: g })}</option>)}
                          </select>
                        </td>
                        <td><input type="number" min={0} step={0.01} className="w-16 rounded border border-border px-1 py-0.5" value={c.default_depth_m ?? ''} onChange={(e) => setClass(i, { default_depth_m: e.target.value === '' ? null : Number(e.target.value) })} /></td>
                        <td>
                          <select className="rounded border border-border px-1 py-0.5" value={c.unit} onChange={(e) => setClass(i, { unit: e.target.value })} aria-label={t('takeoff_ai.col_unit', { defaultValue: 'Unit' })}>
                            {CLASS_UNITS.map((u) => <option key={u} value={u}>{u || t('takeoff_ai.unit_auto', { defaultValue: 'auto' })}</option>)}
                          </select>
                        </td>
                        <td><input className="w-40 rounded border border-border px-1 py-0.5" value={synonymsToText(c.synonyms)} onChange={(e) => setClass(i, { synonyms: textToSynonyms(e.target.value) })} /></td>
                        <td>
                          <input className="w-24 rounded border border-border px-1 py-0.5" value={synonymsToText(c.hatch_patterns ?? [])} onChange={(e) => setClass(i, { hatch_patterns: textToSynonyms(e.target.value) })} />
                          <input type="color" className="ms-1 h-5 w-6 align-middle" value={c.colour_hint ?? '#000000'} onChange={(e) => setClass(i, { colour_hint: e.target.value })} aria-label={t('takeoff_ai.col_colour', { defaultValue: 'Fill colour' })} />
                        </td>
                        <td><input className="w-14 rounded border border-border px-1 py-0.5" value={c.symbol ?? ''} onChange={(e) => setClass(i, { symbol: e.target.value })} /></td>
                        <td><input className="w-24 rounded border border-border px-1 py-0.5" value={c.boq_section ?? ''} onChange={(e) => setClass(i, { boq_section: e.target.value })} /></td>
                        <td>
                          <button type="button" aria-label={t('takeoff_ai.remove_class', { defaultValue: 'Remove class' })} onClick={() => setDraft({ ...draft, classes: draft.classes.filter((_, j) => j !== i) })}>
                            <Trash2 size={13} />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <button type="button" className="mt-1 flex items-center gap-1 text-xs text-content-secondary underline" onClick={() => setDraft({ ...draft, classes: [...draft.classes, emptyClass()] })}>
                  <Plus size={12} />
                  {t('takeoff_ai.add_class', { defaultValue: 'Add class' })}
                </button>
              </div>
              <div className="flex gap-2 pt-2">
                <Button size="sm" onClick={() => save.mutate(draft)} disabled={save.isPending} data-testid="ai-profile-save">
                  {t('common.save', { defaultValue: 'Save' })}
                </Button>
                {draft.origin === 'custom' && (
                  <Button size="sm" variant="ghost" onClick={() => reset.mutate(draft.key)}>
                    {t('takeoff_ai.reset_profile', { defaultValue: 'Restore the shipped version' })}
                  </Button>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
