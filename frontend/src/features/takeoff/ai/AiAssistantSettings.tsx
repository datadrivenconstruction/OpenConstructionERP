// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Company behaviour of the document chat and the AI takeoff, in two separate blocks, plus the
 * per-trade takeoff profiles. Provider and key stay in the company AI default card above it.
 * Reachable from Settings and from "Configure" in the document chat.
 */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Layers, Undo2 } from 'lucide-react';
import { Button } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { AiProfilesDialog } from './AiProfilesDialog';
import { aiTakeoffApi, assistantApi, type AssistantSettings, type ChatActionLevel, type PageScope } from './aiTakeoffApi';

export const INSTRUCTIONS_LIMIT = 4000;
const LEVELS: ChatActionLevel[] = ['read_only', 'measure', 'measure_and_boq', 'all'];
const SCOPES: PageScope[] = ['current', 'selected', 'all'];

/** Error keys of a settings form, empty when it can be saved. Mirrors the server's checks. */
export function assistantFormErrors(s: AssistantSettings): string[] {
  const out: string[] = [];
  const inRange = (v: number, lo: number, hi: number) => Number.isFinite(v) && v >= lo && v <= hi;
  if (!inRange(s.document_chat.temperature, 0, 1)) out.push('chat_temperature');
  if (!inRange(s.ai_takeoff.temperature, 0, 1)) out.push('takeoff_temperature');
  if (!inRange(s.ai_takeoff.min_confidence, 0, 1)) out.push('min_confidence');
  if (!inRange(s.ai_takeoff.label_tolerance_pct, 0, 50)) out.push('label_tolerance');
  if (s.document_chat.instructions.length > INSTRUCTIONS_LIMIT) out.push('chat_instructions');
  if (s.ai_takeoff.instructions.length > INSTRUCTIONS_LIMIT) out.push('takeoff_instructions');
  return out;
}

const INPUT = 'mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm';
const LABEL = 'block text-2xs font-semibold text-content-tertiary';

export function AiAssistantSettings({ compact = false }: { compact?: boolean }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const q = useQuery({ queryKey: ['ai-assistant-settings'], queryFn: assistantApi.get });
  const profilesQ = useQuery({ queryKey: ['ai-takeoff-profiles'], queryFn: aiTakeoffApi.profiles });
  const [form, setForm] = useState<AssistantSettings | null>(null);
  const [profilesOpen, setProfilesOpen] = useState(false);

  useEffect(() => {
    if (q.data) setForm({ document_chat: { ...q.data.document_chat }, ai_takeoff: { ...q.data.ai_takeoff } });
  }, [q.data]);

  const fail = (e: unknown) =>
    addToast({ type: 'error', title: t('takeoff_ai.action_failed', { defaultValue: 'That did not work' }), message: e instanceof Error ? e.message : '' });
  const onSaved = () => void qc.invalidateQueries({ queryKey: ['ai-assistant-settings'] });
  const save = useMutation({
    mutationFn: (s: AssistantSettings) => assistantApi.save(s),
    onSuccess: () => {
      addToast({ type: 'success', title: t('ai_settings.saved', { defaultValue: 'AI settings saved' }) });
      onSaved();
    },
    onError: fail,
  });
  const undo = useMutation({ mutationFn: assistantApi.undo, onSuccess: onSaved, onError: fail });

  if (!form) {
    return (
      <section className="rounded-lg border border-border bg-surface-elevated p-4 text-sm" data-testid="ai-assistant-settings">
        {q.isError ? (
          <div role="alert" className="space-y-2">
            <p className="text-semantic-error">
              {t('ai_settings.load_failed', { defaultValue: 'The AI settings could not be loaded.' })}
            </p>
            <button type="button" onClick={() => void q.refetch()} className="rounded-md border border-border px-2 py-1 text-xs hover:bg-surface-secondary">
              {t('common.retry', { defaultValue: 'Retry' })}
            </button>
          </div>
        ) : (
          <p className="text-content-tertiary" aria-live="polite">
            {t('ai_settings.loading', { defaultValue: 'Loading the AI settings...' })}
          </p>
        )}
      </section>
    );
  }
  const errors = assistantFormErrors(form);
  const chat = (patch: Partial<AssistantSettings['document_chat']>) => setForm({ ...form, document_chat: { ...form.document_chat, ...patch } });
  const take = (patch: Partial<AssistantSettings['ai_takeoff']>) => setForm({ ...form, ai_takeoff: { ...form.ai_takeoff, ...patch } });
  const grid = compact ? 'grid gap-3' : 'grid gap-3 sm:grid-cols-2';

  return (
    <section className="space-y-4 rounded-lg border border-border bg-surface-elevated p-4 lg:col-span-2" data-testid="ai-assistant-settings">
      <div>
        <h3 className="text-sm font-semibold">{t('ai_settings.title', { defaultValue: 'How the AI works for your company' })}</h3>
        <p className="mt-1 text-xs text-content-tertiary">
          {t('ai_settings.hint', { defaultValue: 'Every suggestion still waits for a person to confirm it. You can also change these settings by asking in the document chat.' })}
        </p>
      </div>

      <fieldset className="space-y-2 rounded border border-border p-3" data-testid="ai-settings-chat">
        <legend className="px-1 text-xs font-semibold">{t('ai_settings.chat_block', { defaultValue: 'Document chat' })}</legend>
        <div className={grid}>
          <label className={LABEL}>
            {t('ai_settings.model', { defaultValue: 'Model (empty = company default)' })}
            <input className={INPUT} value={form.document_chat.model} onChange={(e) => chat({ model: e.target.value })} data-testid="ai-chat-model" />
          </label>
          <label className={LABEL}>
            {t('ai_settings.allowed_actions', { defaultValue: 'The chat may propose' })}
            <select className={INPUT} value={form.document_chat.allowed_actions} onChange={(e) => chat({ allowed_actions: e.target.value as ChatActionLevel })} data-testid="ai-chat-level">
              {LEVELS.map((l) => (
                <option key={l} value={l}>{t(`ai_settings.level_${l}`, { defaultValue: l })}</option>
              ))}
            </select>
          </label>
          <label className={LABEL}>
            {t('ai_settings.temperature', { defaultValue: 'Creativity (0 = strict, 1 = free)' })}
            <input type="number" min={0} max={1} step={0.1} className={INPUT} value={form.document_chat.temperature} onChange={(e) => chat({ temperature: Number(e.target.value) })} />
          </label>
        </div>
        <label className={LABEL}>
          {t('ai_settings.instructions', { defaultValue: 'Standing instructions added to every request' })}
          <textarea rows={3} className={INPUT} value={form.document_chat.instructions} placeholder={t('ai_settings.instructions_example', { defaultValue: 'e.g. hardscape, softscape, demolition; quantities in SF/LF/CY/EA' })} onChange={(e) => chat({ instructions: e.target.value })} data-testid="ai-chat-instructions" />
        </label>
      </fieldset>

      <fieldset className="space-y-2 rounded border border-border p-3" data-testid="ai-settings-takeoff">
        <legend className="px-1 text-xs font-semibold">{t('ai_settings.takeoff_block', { defaultValue: 'AI takeoff (PDF)' })}</legend>
        <div className={grid}>
          <label className={LABEL}>
            {t('ai_settings.model', { defaultValue: 'Model (empty = company default)' })}
            <input className={INPUT} value={form.ai_takeoff.model} onChange={(e) => take({ model: e.target.value })} />
          </label>
          <label className={LABEL}>
            {t('ai_settings.default_profile', { defaultValue: 'Default takeoff profile' })}
            <select className={INPUT} value={form.ai_takeoff.default_profile_key} onChange={(e) => take({ default_profile_key: e.target.value })} data-testid="ai-default-profile">
              <option value="">{t('ai_settings.profile_none', { defaultValue: 'Not set' })}</option>
              {(profilesQ.data?.profiles ?? []).filter((p) => p.enabled).map((p) => (
                <option key={p.key} value={p.key}>{p.name}</option>
              ))}
            </select>
          </label>
          <label className={LABEL}>
            {t('ai_settings.strictness', { defaultValue: 'Strictness: minimum confidence' })} ({Math.round(form.ai_takeoff.min_confidence * 100)} %)
            <input type="range" min={0} max={1} step={0.05} className="mt-1 w-full" value={form.ai_takeoff.min_confidence} onChange={(e) => take({ min_confidence: Number(e.target.value) })} data-testid="ai-strictness" />
          </label>
          <label className={LABEL}>
            {t('ai_settings.temperature', { defaultValue: 'Creativity (0 = strict, 1 = free)' })}
            <input type="number" min={0} max={1} step={0.1} className={INPUT} value={form.ai_takeoff.temperature} onChange={(e) => take({ temperature: Number(e.target.value) })} />
          </label>
          <label className={LABEL}>
            {t('ai_settings.label_tolerance', { defaultValue: 'Flag a difference to the drawing label above (%)' })}
            <input type="number" min={0} max={50} step={0.5} className={INPUT} value={form.ai_takeoff.label_tolerance_pct} onChange={(e) => take({ label_tolerance_pct: Number(e.target.value) })} data-testid="ai-label-tolerance" />
          </label>
          <label className={LABEL}>
            {t('ai_settings.page_scope', { defaultValue: 'Pages to run on by default' })}
            <select className={INPUT} value={form.ai_takeoff.page_scope} onChange={(e) => take({ page_scope: e.target.value as PageScope })}>
              {SCOPES.map((s) => (
                <option key={s} value={s}>{t(`ai_settings.scope_${s}`, { defaultValue: s })}</option>
              ))}
            </select>
          </label>
        </div>
        <label className="flex items-center gap-2 text-xs">
          <input type="checkbox" checked={form.ai_takeoff.use_printed_scale} onChange={(e) => take({ use_printed_scale: e.target.checked })} />
          {t('ai_settings.use_printed_scale', { defaultValue: 'Use the scale printed on each page when it was not calibrated by hand' })}
        </label>
        <label className="flex items-center gap-2 text-xs">
          <input type="checkbox" checked={form.ai_takeoff.require_calibration} onChange={(e) => take({ require_calibration: e.target.checked })} data-testid="ai-require-calibration" />
          {t('ai_settings.require_calibration', { defaultValue: 'Refuse to run on pages without a scale' })}
        </label>
        <label className={LABEL}>
          {t('ai_settings.instructions', { defaultValue: 'Standing instructions added to every request' })}
          <textarea rows={3} className={INPUT} value={form.ai_takeoff.instructions} onChange={(e) => take({ instructions: e.target.value })} data-testid="ai-takeoff-instructions" />
        </label>
        <Button size="sm" variant="secondary" onClick={() => setProfilesOpen(true)} data-testid="ai-settings-profiles">
          <Layers size={13} />
          {t('ai_settings.trade_profiles', { defaultValue: 'Trade profiles: items, units, depths, legends' })}
        </Button>
      </fieldset>

      {errors.length > 0 && (
        <ul className="text-xs text-semantic-error" data-testid="ai-settings-errors">
          {errors.map((e) => (
            <li key={e}>{t(`ai_settings.err_${e}`, { defaultValue: e })}</li>
          ))}
        </ul>
      )}
      <div className="flex gap-2">
        <Button size="sm" onClick={() => save.mutate(form)} disabled={save.isPending || errors.length > 0} data-testid="ai-settings-save">
          {t('common.save', { defaultValue: 'Save' })}
        </Button>
        <Button size="sm" variant="ghost" onClick={() => undo.mutate()} disabled={!q.data?.can_undo || undo.isPending} data-testid="ai-settings-undo">
          <Undo2 size={13} />
          {t('ai_settings.undo', { defaultValue: 'Undo last change' })}
        </Button>
      </div>
      <AiProfilesDialog open={profilesOpen} onClose={() => setProfilesOpen(false)} />
    </section>
  );
}
