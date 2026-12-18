// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * AI takeoff review panel. One run per page: vector geometry first, a model only names regions
 * the legend could not. Every candidate is listed with its confidence; nothing reaches a bill
 * until the reviewer accepts it, and the whole run can be undone.
 */
import { AiKeyMissingNotice, isAiKeyMissingError } from '@/shared/ui/ai/AiKeyMissingNotice';
import { fmtList, fmtQuantity } from '@/shared/lib/formatters';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, CheckCheck, FileSpreadsheet, Loader2, Settings2, Sparkles, Undo2, X } from 'lucide-react';
import { Button } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { usePreferencesStore } from '@/stores/usePreferencesStore';
import { confidenceBand, FALLBACK_CONFIDENCE_THRESHOLDS } from '../lib/confidenceBand';
import { AiProfilesDialog } from './AiProfilesDialog';
import { aiTakeoffApi, assistantApi, type AiCandidate, type PageScope } from './aiTakeoffApi';
import {
  candidateQuantity,
  classesFor,
  costLabel,
  countByStatus,
  droppedReasons,
  filterCandidates,
  groupCandidates,
  groupProfiles,
  profileNameKey,
  isTerminalRun,
  overridesSummary,
  parsePagesInput,
  proposedByClass,
  safeAcceptIds,
  sendableIds,
  toSuggestion,
  type CandidateFilter,
  type ViewerSuggestion,
} from './lib';

export interface AiTakeoffPanelProps {
  open: boolean;
  onClose: () => void;
  projectId: string;
  documentId: string;
  page: number;
  scalePixelsPerUnit: number | null;
  /** Group name the viewer files suggestions under. */
  group: string;
  /** Drop the run's proposals on the canvas as provisional suggestions. */
  onSuggestions: (list: (ViewerSuggestion & { group: string })[]) => void;
  /** Select a suggestion on the canvas (highlights its shape). */
  onFocus: (suggestionId: string) => void;
  /** Remove suggestions from the canvas once decided or undone. */
  onClear: (suggestionIds: string[]) => void;
}

const BAND_CLASS: Record<string, string> = {
  high: 'bg-semantic-success-bg text-semantic-success',
  medium: 'bg-semantic-warning-bg text-semantic-warning',
  low: 'bg-semantic-error-bg text-semantic-error',
  unknown: 'bg-surface-secondary text-content-tertiary',
};

export function AiTakeoffPanel(p: AiTakeoffPanelProps) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const system = usePreferencesStore((s) => s.measurementSystem);
  const [profileKey, setProfileKey] = useState('');
  const [runIds, setRunIds] = useState<{ id: string; page: number }[]>([]);
  const [runId, setRunId] = useState<string | null>(null);
  const [scope, setScope] = useState<PageScope | ''>('');
  const [pagesText, setPagesText] = useState('');
  const [printed, setPrinted] = useState<boolean | null>(null);
  const [boqId, setBoqId] = useState('');
  const [profileQuery, setProfileQuery] = useState('');
  const [filter, setFilter] = useState<CandidateFilter>('all');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [profilesOpen, setProfilesOpen] = useState(false);
  const dropped = useRef<string | null>(null);

  const profilesQ = useQuery({ queryKey: ['ai-takeoff-profiles'], queryFn: aiTakeoffApi.profiles, enabled: p.open });
  const metaQ = useQuery({ queryKey: ['ai-takeoff-meta'], queryFn: aiTakeoffApi.meta, enabled: p.open });
  const settingsQ = useQuery({ queryKey: ['ai-assistant-settings'], queryFn: assistantApi.get, enabled: p.open });
  const boqsQ = useQuery({ queryKey: ['ai-takeoff-boqs', p.projectId], queryFn: () => aiTakeoffApi.boqs(p.projectId), enabled: p.open });
  const companyTakeoff = settingsQ.data?.ai_takeoff;
  const activeProfile = profileKey || companyTakeoff?.default_profile_key || 'landscape';
  const activeScope: PageScope = scope || companyTakeoff?.page_scope || 'current';
  const runQ = useQuery({
    queryKey: ['ai-takeoff-run', runId],
    queryFn: () => aiTakeoffApi.run(runId as string),
    enabled: !!runId,
    refetchInterval: (q) => (q.state.data && isTerminalRun(q.state.data.status) ? false : 1500),
  });
  const run = runQ.data;
  const ready = !!run && ['review', 'applied', 'undone'].includes(run.status);
  const candQ = useQuery({
    queryKey: ['ai-takeoff-candidates', runId, run?.status, run?.accepted_count],
    queryFn: () => aiTakeoffApi.candidates(runId as string),
    enabled: !!runId && ready,
  });
  const all = useMemo(() => candQ.data?.candidates ?? [], [candQ.data]);
  const profileLabel = (x: { key: string; name: string; origin?: string; classes: unknown[]; enabled: boolean }) => {
    const key = profileNameKey(x as never);
    return key ? t(key, { defaultValue: x.name }) : x.name;
  };
  const profile = profilesQ.data?.profiles.find((x) => x.key === (run?.profile_key ?? activeProfile));
  const groups = useMemo(() => groupCandidates(filterCandidates(all, filter)), [all, filter]);
  const shown = useMemo(() => filterCandidates(all, filter), [all, filter]);
  const counts = useMemo(() => countByStatus(all), [all]);

  // Put the proposals on the canvas once per run, so a shape can be seen where it is.
  useEffect(() => {
    if (!runId || dropped.current === runId || !candQ.data || run?.status !== 'review') return;
    dropped.current = runId;
    p.onSuggestions(
      candQ.data.candidates.filter((c) => c.review_status === 'proposed').map((c) => toSuggestion(c, runId, p.group, system)),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId, candQ.data, run?.status]);

  const suggestionId = (c: AiCandidate) => `aip_${runId}_${c.id}`;
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['ai-takeoff-run', runId] });
    void qc.invalidateQueries({ queryKey: ['ai-takeoff-candidates'] });
    void qc.invalidateQueries({ queryKey: ['ai-takeoff-meta'] });
  };
  const [keyMissing, setKeyMissing] = useState(false);
  const fail = (e: unknown) => {
    const message = e instanceof Error ? e.message : '';
    if (isAiKeyMissingError(message)) {
      setKeyMissing(true);
      return;
    }
    addToast({ type: 'error', title: t('takeoff_ai.action_failed', { defaultValue: 'That did not work' }), message });
  };

  const start = useMutation({
    mutationFn: () =>
      aiTakeoffApi.startBatch({
        project_id: p.projectId,
        document_id: p.documentId,
        profile_key: activeProfile,
        page_scope: activeScope,
        current_page: p.page,
        pages: activeScope === 'selected' ? parsePagesInput(pagesText) : null,
        page_scales: p.scalePixelsPerUnit ? { [String(p.page)]: p.scalePixelsPerUnit } : {},
        use_printed_scale: printed,
      }),
    onSuccess: (r) => {
      dropped.current = null;
      setSelected(new Set());
      setRunIds(r.runs.map((x) => ({ id: x.id, page: x.page })));
      setRunId(r.runs[0]?.id ?? null);
    },
    onError: fail,
  });
  const toBoq = useMutation({
    mutationFn: () => aiTakeoffApi.sendToBoq(runId as string, { boq_id: boqId }),
    onSuccess: (r) => {
      addToast({
        type: r.skipped.length ? 'warning' : 'success',
        title: t('takeoff_ai.sent_to_boq', { defaultValue: '{{n}} BOQ positions created, each linked to its measurement', n: r.created.length }),
        message: r.skipped.length ? t('takeoff_ai.sent_skipped', { defaultValue: '{{n}} could not be added', n: r.skipped.length }) : '',
      });
      refresh();
    },
    onError: fail,
  });
  const accept = useMutation({
    mutationFn: (v: { ids: string[] | null; ack: boolean; min?: number }) =>
      aiTakeoffApi.accept(runId as string, { measurement_ids: v.ids, acknowledge_unsure: v.ack, min_confidence: v.min ?? null }),
    onSuccess: (r) => {
      p.onClear(all.filter((c) => r.measurement_ids.includes(c.id)).map(suggestionId));
      setSelected(new Set());
      addToast({
        type: r.unsure_skipped > 0 || r.blocked > 0 ? 'warning' : 'success',
        title: t('takeoff_ai.accepted', { defaultValue: '{{n}} accepted', n: r.confirmed }),
        message:
          r.unsure_skipped > 0 || r.blocked > 0
            ? t('takeoff_ai.accept_skipped', {
                defaultValue: '{{u}} unsure and {{b}} without a quantity were left for you to decide.',
                u: r.unsure_skipped,
                b: r.blocked,
              })
            : '',
      });
      refresh();
    },
    onError: fail,
  });
  const reject = useMutation({
    mutationFn: (ids: string[] | null) => aiTakeoffApi.reject(runId as string, { measurement_ids: ids }),
    onSuccess: (_r, ids) => {
      p.onClear((ids ? all.filter((c) => ids.includes(c.id)) : all.filter((c) => c.review_status === 'proposed')).map(suggestionId));
      setSelected(new Set());
      refresh();
    },
    onError: fail,
  });
  const undo = useMutation({
    mutationFn: () => aiTakeoffApi.undo(runId as string),
    onSuccess: (r) => {
      p.onClear(all.map(suggestionId));
      addToast({
        type: 'info',
        title: t('takeoff_ai.undone', { defaultValue: 'Run undone: {{n}} removed', n: r.undone }),
        message:
          r.kept_linked > 0
            ? t('takeoff_ai.undone_kept', { defaultValue: '{{n}} already used in a bill were kept.', n: r.kept_linked })
            : '',
      });
      refresh();
    },
    onError: fail,
  });
  const edit = useMutation({
    mutationFn: (v: { id: string; class_key: string }) => aiTakeoffApi.editCandidate(runId as string, v.id, { class_key: v.class_key }),
    onSuccess: refresh,
    onError: fail,
  });

  if (!p.open) return null;
  const busy = start.isPending || (!!run && !isTerminalRun(run.status));
  const aiState = metaQ.data?.ai;
  const toggle = (id: string) =>
    setSelected((prev) => {
      const n = new Set(prev);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  const proposedShown = shown.filter((c) => c.review_status === 'proposed');
  const selectedIds = [...selected];
  const needsAck = all.some((c) => selected.has(c.id) && c.unsure);

  return (
    <aside
      className="fixed right-3 top-16 bottom-3 z-40 flex w-[26rem] max-w-[95vw] flex-col rounded-lg border border-border bg-surface-elevated shadow-xl"
      aria-label={t('takeoff_ai.title', { defaultValue: 'AI takeoff' })}
      data-testid="ai-takeoff-panel"
    >
      <header className="flex items-center gap-2 border-b border-border px-3 py-2">
        <Sparkles size={16} className="text-fuchsia-500" aria-hidden />
        <h2 className="min-w-0 flex-1 truncate text-sm font-semibold">{t('takeoff_ai.title', { defaultValue: 'AI takeoff' })}</h2>
        <button type="button" onClick={() => setProfilesOpen(true)} className="rounded p-1 text-content-tertiary hover:bg-surface-secondary" title={t('takeoff_ai.profiles', { defaultValue: 'Recognition profiles' })} aria-label={t('takeoff_ai.profiles', { defaultValue: 'Recognition profiles' })} data-testid="ai-profiles-open">
          <Settings2 size={15} />
        </button>
        <button type="button" onClick={p.onClose} className="rounded p-1 text-content-tertiary hover:bg-surface-secondary" aria-label={t('common.close', { defaultValue: 'Close' })}>
          <X size={15} />
        </button>
      </header>

      <div className="space-y-2 border-b border-border px-3 py-2">
        <div className="flex items-end gap-2">
          <label className="flex-1 text-2xs font-semibold text-content-tertiary">
            {t('takeoff_ai.profile', { defaultValue: 'Trade profile' })}
            <input value={profileQuery} onChange={(e) => setProfileQuery(e.target.value)} placeholder={t('takeoff_ai.profile_search', { defaultValue: 'Search trades' })} className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" data-testid="ai-profile-search" />
            <select value={activeProfile} onChange={(e) => setProfileKey(e.target.value)} className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" data-testid="ai-profile-select">
              {groupProfiles(profilesQ.data?.profiles ?? [], profileQuery, profileLabel).map((g) => (
                <optgroup key={g.discipline} label={t(`takeoff_ai.discipline.${g.discipline}`, { defaultValue: g.discipline })}>
                  {g.profiles.map((x) => (
                    <option key={x.key} value={x.key}>{profileLabel(x)}</option>
                  ))}
                </optgroup>
              ))}
            </select>
          </label>
          <Button size="sm" onClick={() => start.mutate()} disabled={busy} data-testid="ai-run-button">
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Sparkles size={14} />}
            {t('takeoff_ai.run', { defaultValue: 'Analyse page' })}
          </Button>
        </div>
        <div className="flex flex-wrap items-end gap-2" data-testid="ai-run-scope">
          <label className="text-2xs font-semibold text-content-tertiary">
            {t('takeoff_ai.scope', { defaultValue: 'Pages' })}
            <select value={activeScope} onChange={(e) => setScope(e.target.value as PageScope)} className="mt-0.5 block rounded border border-border bg-surface-primary px-2 py-1 text-sm" data-testid="ai-scope-select">
              {(['current', 'selected', 'all'] as PageScope[]).map((s) => (
                <option key={s} value={s}>{t(`ai_settings.scope_${s}`, { defaultValue: s })}</option>
              ))}
            </select>
          </label>
          {activeScope === 'selected' && (
            <label className="text-2xs font-semibold text-content-tertiary">
              {t('takeoff_ai.pages_input', { defaultValue: 'e.g. 3-5, 8' })}
              <input value={pagesText} onChange={(e) => setPagesText(e.target.value)} className="mt-0.5 block w-28 rounded border border-border bg-surface-primary px-2 py-1 text-sm" data-testid="ai-pages-input" />
            </label>
          )}
          <label className="flex items-center gap-1 pb-1 text-2xs text-content-secondary">
            <input type="checkbox" checked={printed ?? companyTakeoff?.use_printed_scale ?? true} onChange={(e) => setPrinted(e.target.checked)} />
            {t('takeoff_ai.use_printed', { defaultValue: 'Use printed scale' })}
          </label>
        </div>
        <p className="text-2xs text-content-tertiary">
          {aiState?.configured
            ? t('takeoff_ai.provider_line', {
                defaultValue: 'Names unclear regions with {{provider}} ({{source}}). Geometry always comes from the drawing.',
                provider: aiState.provider,
                source: aiState.source === 'tenant' ? t('takeoff_ai.source_tenant', { defaultValue: 'company default' }) : t('takeoff_ai.source_user', { defaultValue: 'your key' }),
              })
            : t('takeoff_ai.no_provider', { defaultValue: 'No AI provider is set. Vector analysis still works; unclear regions stay unnamed.' })}
        </p>
      </div>

      {runIds.length > 1 && (
        <div className="flex flex-wrap gap-1 border-b border-border px-3 py-1.5 text-2xs" data-testid="ai-run-pages">
          {runIds.map((r) => (
            <button key={r.id} type="button" aria-pressed={runId === r.id} onClick={() => { dropped.current = null; setRunId(r.id); }} className={`rounded-full px-2 py-0.5 ${runId === r.id ? 'bg-oe-blue text-white' : 'bg-surface-secondary'}`}>
              {t('takeoff_ai.page_n', { defaultValue: 'Page {{n}}', n: r.page })}
            </button>
          ))}
        </div>
      )}
      {(keyMissing || run?.failure_reason === 'ai_not_configured') && (
        <AiKeyMissingNotice className="border-b border-border px-3 py-2 text-xs" />
      )}
      {run && (
        <div className="space-y-1 border-b border-border px-3 py-2 text-xs" data-testid="ai-run-summary">
          <p className="text-2xs text-content-tertiary" data-testid="ai-provenance">
            {t('takeoff_ai.provenance', { defaultValue: 'Profile {{profile}}', profile: run.profile_key ?? '' })}
            {overridesSummary(run.overrides) && ` + ${overridesSummary(run.overrides)}`}
            {run.scale_source === 'printed' && ` · ${t('takeoff_ai.scale_printed', { defaultValue: 'scale read from the sheet' })}`}
          </p>
          {run.status === 'failed' && (
            <p className="flex items-center gap-1 text-semantic-error">
              <AlertTriangle size={13} />
              {t(`takeoff_ai.reason_${run.failure_reason}`, { defaultValue: run.failure_reason ?? 'failed' })}
            </p>
          )}
          {run.quality && (
            <p className={run.quality.class === 'good' ? 'text-semantic-success' : 'text-semantic-warning'} data-testid="ai-quality">
              {run.quality.class === 'good'
                ? t('takeoff_ai.quality_good', { defaultValue: 'Good drawing: vector geometry, dimensions and a scale.' })
                : t('takeoff_ai.quality_poor', { defaultValue: 'Poor drawing: results below are marked unsure. Check each against the sheet.' })}
              {run.quality.reasons.length > 0 && (
                <span className="ml-1 text-content-tertiary">
                  ({fmtList(run.quality.reasons.map((r) => t(`takeoff_ai.q_${r}`, { defaultValue: r })))})
                </span>
              )}
            </p>
          )}
          <p className="text-content-tertiary">
            {run.pipeline === 'raster'
              ? t('takeoff_ai.pipeline_raster', { defaultValue: 'Scanned page: read from the image, not from vectors.' })
              : t('takeoff_ai.pipeline_vector', { defaultValue: 'Read from the drawing vectors.' })}
            {run.legend.length > 0 && ` ${t('takeoff_ai.legend_rows', { defaultValue: '{{n}} legend rows matched.', n: run.legend.length })}`}
            {run.total_tokens > 0 && ` ${t('takeoff_ai.usage', { defaultValue: '{{tokens}} tokens, {{cost}}.', tokens: run.total_tokens, cost: costLabel(run.cost_usd_estimate) })}`}
          </p>
          {run.filter && run.filter.total > run.filter.kept && (
            <p className="text-content-tertiary" data-testid="ai-filter-summary">
              {t('takeoff_ai.filter_summary', {
                defaultValue: 'Kept {{kept}} of {{total}}, dropped {{dropped}}: {{reasons}}',
                kept: run.filter.kept,
                total: run.filter.total,
                dropped: run.filter.total - run.filter.kept,
                reasons: fmtList(droppedReasons(run.filter).map(([r, n]) => `${t(`takeoff_ai.drop_${r}`, { defaultValue: r })} ${n}`)),
              })}
            </p>
          )}
          {run.notes.includes('cost_cap') && (
            <p className="text-semantic-warning">{t('takeoff_ai.note_cost_cap', { defaultValue: 'The AI spend cap was reached: the model step was skipped.' })}</p>
          )}
          {run.notes.includes('label_stage_failed') && (
            <p className="text-semantic-warning">{t('takeoff_ai.note_label_failed', { defaultValue: 'The AI provider did not answer. The vector results are kept.' })}</p>
          )}
        </div>
      )}

      {ready && (
        <>
          <div className="flex flex-wrap items-center gap-1.5 border-b border-border px-3 py-1.5 text-xs" data-testid="ai-bulk-bar">
            {(['all', 'confident', 'unsure', 'decided'] as CandidateFilter[]).map((f) => (
              <button key={f} type="button" onClick={() => setFilter(f)} aria-pressed={filter === f} className={`rounded-full px-2 py-0.5 ${filter === f ? 'bg-oe-blue text-white' : 'bg-surface-secondary text-content-secondary'}`}>
                {t(`takeoff_ai.filter_${f}`, { defaultValue: f })}
                {f === 'unsure' && counts.unsure > 0 ? ` ${counts.unsure}` : ''}
              </button>
            ))}
            <span className="ml-auto text-content-tertiary">
              {t('takeoff_ai.counts', { defaultValue: '{{p}} open, {{c}} accepted, {{r}} rejected', p: counts.proposed, c: counts.confirmed, r: counts.rejected })}
            </span>
          </div>
          <div className="flex flex-wrap gap-1.5 border-b border-border px-3 py-1.5">
            <Button size="sm" variant="secondary" disabled={safeAcceptIds(all).length === 0 || accept.isPending} onClick={() => accept.mutate({ ids: safeAcceptIds(all), ack: false })} data-testid="ai-accept-confident">
              <CheckCheck size={13} />
              {t('takeoff_ai.accept_confident', { defaultValue: 'Accept all confident ({{n}})', n: safeAcceptIds(all).length })}
            </Button>
            <Button size="sm" variant="secondary" disabled={selectedIds.length === 0 || accept.isPending} onClick={() => accept.mutate({ ids: selectedIds, ack: needsAck })} data-testid="ai-accept-selected">
              {t('takeoff_ai.accept_selected', { defaultValue: 'Accept selected' })}
            </Button>
            <Button size="sm" variant="secondary" disabled={selectedIds.length === 0 || reject.isPending} onClick={() => reject.mutate(selectedIds)} data-testid="ai-reject-selected">
              {t('takeoff_ai.reject_selected', { defaultValue: 'Reject selected' })}
            </Button>
            <Button size="sm" variant="ghost" disabled={undo.isPending || run?.status === 'undone'} onClick={() => undo.mutate()} data-testid="ai-undo-run">
              <Undo2 size={13} />
              {t('takeoff_ai.undo_run', { defaultValue: 'Undo whole run' })}
            </Button>
          </div>
          {proposedByClass(all).length > 1 && (
            <div className="flex flex-wrap items-center gap-1 border-b border-border px-3 py-1.5 text-2xs" data-testid="ai-class-bar">
              <span className="text-content-tertiary">{t('takeoff_ai.by_class', { defaultValue: 'By class:' })}</span>
              {proposedByClass(all).map((g) => (
                <span key={g.key} className="inline-flex items-center gap-0.5 rounded-full bg-surface-secondary px-1.5 py-0.5">
                  <span className="truncate max-w-[8rem]">{g.label} ({g.ids.length})</span>
                  <button type="button" className="text-semantic-success" disabled={accept.isPending} onClick={() => accept.mutate({ ids: g.ids, ack: false })} aria-label={t('takeoff_ai.accept_class', { defaultValue: 'Accept class' })} title={t('takeoff_ai.accept_class', { defaultValue: 'Accept class' })}>
                    <CheckCheck size={11} />
                  </button>
                  <button type="button" className="text-semantic-error" disabled={reject.isPending} onClick={() => reject.mutate(g.ids)} aria-label={t('takeoff_ai.reject_class', { defaultValue: 'Reject class' })} title={t('takeoff_ai.reject_class', { defaultValue: 'Reject class' })}>
                    <X size={11} />
                  </button>
                </span>
              ))}
              <Button size="sm" variant="ghost" disabled={reject.isPending || counts.proposed === 0} onClick={() => reject.mutate(null)} data-testid="ai-reject-all">
                {t('takeoff_ai.reject_all', { defaultValue: 'Reject all' })}
              </Button>
            </div>
          )}
          {needsAck && (
            <p className="flex items-center gap-1 border-b border-border bg-semantic-warning-bg px-3 py-1 text-2xs text-semantic-warning" data-testid="ai-ack-warning">
              <AlertTriangle size={12} />
              {t('takeoff_ai.ack_unsure', { defaultValue: 'Your selection includes unsure items. Accepting confirms you checked them on the drawing.' })}
            </p>
          )}
          <div className="min-h-0 flex-1 overflow-y-auto">
            {shown.length === 0 ? (
              <p className="p-4 text-center text-sm text-content-tertiary" data-testid="ai-empty">
                {t('takeoff_ai.empty', { defaultValue: 'Nothing found that is clear enough to suggest on this page.' })}
              </p>
            ) : (
              <ul className="divide-y divide-border">
                {groups.map((g) => (
                  <li key={g.key} data-testid="ai-group">
                    <div className="flex items-center gap-2 bg-surface-secondary px-3 py-1 text-2xs font-semibold">
                      <span className="flex-1 truncate">{g.label} ({g.items.length})</span>
                      <span>{fmtQuantity(g.total, 2)} {g.unit}</span>
                      {g.flagged > 0 && <span className="text-semantic-warning">{t('takeoff_ai.group_flagged', { defaultValue: '{{n}} differ from the drawing', n: g.flagged })}</span>}
                      <button type="button" className="underline" onClick={() => setSelected(new Set(g.items.filter((c) => c.review_status === 'proposed').map((c) => c.id)))}>
                        {t('takeoff_ai.select_group', { defaultValue: 'Select item' })}
                      </button>
                    </div>
                    <ul className="divide-y divide-border">
                {g.items.map((c) => {
                  const band = confidenceBand(c.confidence, FALLBACK_CONFIDENCE_THRESHOLDS);
                  const decided = c.review_status !== 'proposed';
                  return (
                    <li key={c.id} className="flex items-start gap-2 px-3 py-2 text-xs" data-testid="ai-candidate">
                      <input type="checkbox" className="mt-1" disabled={decided} checked={selected.has(c.id)} onChange={() => toggle(c.id)} aria-label={t('takeoff_ai.select', { defaultValue: 'Select' })} />
                      <button type="button" className="min-w-0 flex-1 text-left" onClick={() => p.onFocus(suggestionId(c))}>
                        <span className="flex items-center gap-1.5">
                          <span className="truncate font-medium">{c.annotation || c.group_name}</span>
                          <span className={`rounded-full px-1.5 py-0.5 text-2xs ${BAND_CLASS[band]}`} title={`${Math.round((c.confidence ?? 0) * 100)} %`}>
                            {t(`takeoff_ai.band_${band}`, { defaultValue: band })}
                          </span>
                          {c.unsure && <span className="rounded-full bg-semantic-warning-bg px-1.5 py-0.5 text-2xs text-semantic-warning">{t('takeoff_ai.unsure', { defaultValue: 'unsure' })}</span>}
                          {decided && <span className="text-2xs text-content-tertiary">{t(`takeoff_ai.status_${c.review_status}`, { defaultValue: c.review_status })}</span>}
                        </span>
                        <span className="block text-content-secondary">
                          {c.value == null
                            ? t('takeoff_ai.no_quantity', { defaultValue: 'No quantity: calibrate the scale' })
                            : c.review?.quantity != null
                              ? `${fmtQuantity(c.review.quantity, 2)} ${c.review.unit}`
                              : `${candidateQuantity(c, system)}${c.volume_m3 != null ? ` · ${candidateQuantity({ value: c.volume_m3, unit: 'm3' }, system)}` : ''}`}
                          {' · '}
                          {Math.round((c.confidence ?? 0) * 100)} %
                          {c.review?.drawing_label && (
                            <span className={c.review.label_flag ? 'ms-1 font-semibold text-semantic-warning' : 'ms-1 text-content-tertiary'} data-testid="ai-drawing-label">
                              {t('takeoff_ai.drawing_label', { defaultValue: 'drawing: {{label}}', label: c.review.drawing_label })}
                              {c.review.label_flag && c.review.label_diff_pct != null && ` (${fmtQuantity(c.review.label_diff_pct, 1)} %)`}
                            </span>
                          )}
                        </span>
                        {c.reason && <span className="block text-2xs text-content-tertiary">{c.reason}</span>}
                      </button>
                      {!decided && (
                        <select
                          value={c.class_key ?? ''}
                          onChange={(e) => e.target.value && edit.mutate({ id: c.id, class_key: e.target.value })}
                          className="w-24 rounded border border-border bg-surface-primary px-1 py-0.5 text-2xs"
                          aria-label={t('takeoff_ai.class', { defaultValue: 'Class' })}
                        >
                          <option value="">{t('takeoff_ai.class_none', { defaultValue: 'Choose class' })}</option>
                          {classesFor(profile, c).map((k) => (
                            <option key={k.key} value={k.key}>{k.label}</option>
                          ))}
                        </select>
                      )}
                    </li>
                  );
                })}
                    </ul>
                  </li>
                ))}
              </ul>
            )}
          </div>
          {sendableIds(all).length > 0 && (
            <div className="flex items-center gap-2 border-t border-border px-3 py-1.5 text-xs" data-testid="ai-send-boq">
              <select value={boqId} onChange={(e) => setBoqId(e.target.value)} className="min-w-0 flex-1 rounded border border-border bg-surface-primary px-1 py-0.5 text-xs" aria-label={t('takeoff_ai.boq', { defaultValue: 'Bill of quantities' })}>
                <option value="">{t('takeoff_ai.choose_boq', { defaultValue: 'Choose a BOQ' })}</option>
                {(boqsQ.data ?? []).map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
              </select>
              <Button size="sm" disabled={!boqId || toBoq.isPending} onClick={() => toBoq.mutate()} data-testid="ai-send-boq-button">
                <FileSpreadsheet size={13} />
                {t('takeoff_ai.send_to_boq', { defaultValue: 'Send {{n}} accepted to BOQ', n: sendableIds(all).length })}
              </Button>
            </div>
          )}
          {proposedShown.length > 0 && (
            <footer className="border-t border-border px-3 py-1.5 text-right">
              <button type="button" className="text-2xs text-content-tertiary underline" onClick={() => setSelected(new Set(proposedShown.map((c) => c.id)))}>
                {t('takeoff_ai.select_all', { defaultValue: 'Select all shown' })}
              </button>
            </footer>
          )}
        </>
      )}
      {!run && <p className="p-4 text-sm text-content-tertiary">{t('takeoff_ai.intro', { defaultValue: 'Pick a trade profile and analyse this page. Nothing is added to a bill until you accept it.' })}</p>}
      <AiProfilesDialog open={profilesOpen} onClose={() => setProfilesOpen(false)} />
    </aside>
  );
}
