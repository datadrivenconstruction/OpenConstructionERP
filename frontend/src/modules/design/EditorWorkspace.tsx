// Design module (ERP side of the design editor link).
/**
 * Design editor page: a full-screen workspace inside the ERP. The canvas runs the browser editor when this ERP
 * publishes one (`ddc-web-editor/1`, bridge `ddc-web-bridge/1`), else the generator already in the module (brief
 * values + live 3D). Every edit in the editor autosaves the person's draft; its quantities and estimate lines show at
 * once on the right, beside the selection. One button makes a revision for acceptance from the draft (the desktop
 * editor's intake). Editing needs a desktop browser and the project's edit right; otherwise look and select.
 */
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Check, CircleHelp, CloudOff, FileInput, FolderOpen, GitCommitVertical, Loader2, Monitor, PanelLeftClose, PanelLeftOpen, PanelRightClose, PanelRightOpen, Redo2, Search, SlidersHorizontal, Undo2 } from 'lucide-react';
import { Button, EmptyState, PageHeader } from '@/shared/ui';
import { projectsApi } from '@/features/projects/api';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useProjectFromUrl } from './useProjectFromUrl';
import { selectionFromUrl } from './linksApi';
import { fetchAiSettings, fetchBrief, fetchRevisions } from './api';
import { bridgeError, connectBridge, framePort, modulePort, type BridgeHost, type BridgeState, type EditorModule } from './bridge/host';
import { DRAFT_FILE, type HostCommand, type SelectedElement, type UndoState } from './bridge/protocol';
import { aiConfigured, chainTip, deviceMode, draftHeader, importOnlyTip, openMessage } from './data/workspace';
import { readConsent, type Payload } from './data/webEditor';
import { currentPayload, forgetPayload, startBackgroundLoad, usePayloadGeneration } from './editorPayload';
import { busy, fetchLocalWebEditorStatus, WEB_EDITOR_LOCAL_KEY } from './webEditorApi';
import { statusLine } from './WebEditorPanel';
import { designAiChat, fetchAiChoice, fetchDraft, fetchEditorErp, fetchRights, makeRevision, queryEditorErp, readDraftPackage, readRevisionFile, saveDraft, type DesignRights, type DraftView } from './draftApi';
import type { RevisionView } from './data/revisions';
import { ACTIVE, ModelForm, useModelEditor } from './ModelPanel';
import { ModelPreview } from './ModelPreview';
import { TipModel } from './TipModel';
import { AiBriefBox, type AiOutcome } from './AiBriefBox';
import { SelectionPanel } from './SelectionPanel';
import { WorkspaceSettings } from './WorkspaceSettings';
import { useLeaveGuard } from './useLeaveGuard';
import { useFillViewport } from './useFillViewport';
import { useDemoServer } from '@/shared/lib/useDemoModules';
import { tr } from './BriefFields';
import { getIntlLocale } from '@/shared/lib/formatters';

export default function EditorWorkspacePage() {
  const { t } = useTranslation();
  useProjectFromUrl();
  const projectId = useProjectContextStore((s) => s.activeProjectId);
  if (!projectId) {
    return (
      <EmptyState icon={<FolderOpen size={28} aria-hidden />} title={tr(t, 'design.brief.no_project')}
        description={tr(t, 'design.editor.no_project_hint')} />
    );
  }
  return <Workspace key={projectId} projectId={projectId} />;
}

const theme = (): 'light' | 'dark' =>
  typeof document !== 'undefined' && document.documentElement.classList.contains('dark') ? 'dark' : 'light';

function readDevice(): 'edit' | 'view' {
  if (typeof window === 'undefined') return 'edit';
  const fine = typeof window.matchMedia === 'function' ? window.matchMedia('(hover: hover) and (pointer: fine)').matches : true;
  return deviceMode({ finePointer: fine, width: window.innerWidth });
}

function useDevice(): 'edit' | 'view' {
  const [d, setD] = useState(readDevice);
  useEffect(() => {
    const on = () => setD(readDevice());
    window.addEventListener('resize', on);
    return () => window.removeEventListener('resize', on);
  }, []);
  return d;
}

type DraftState = { status: 'idle' } | { status: 'saving' } | { status: 'saved'; at: string } | { status: 'failed'; reason: string };

const time = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString(getIntlLocale(), { hour: '2-digit', minute: '2-digit' });
};

/** Why a revision could not be made, in words: someone else edits, or the chain moved on under the draft. */
export function revisionError(t: ReturnType<typeof useTranslation>['t'], e: unknown): string {
  const err = bridgeError(e);
  const body = (e as { body?: { detail?: unknown } })?.body?.detail;
  const who = body && typeof body === 'object' ? (body as { held_by?: string }).held_by : undefined;
  if (err.code === 'locked' && who) return tr(t, 'design.workspace.locked', { who });
  if (err.code === 'locked') return tr(t, 'design.workspace.stale');
  if (body && typeof body === 'object' && (body as { code?: string }).code === 'revision_too_large') return tr(t, 'design.workspace.too_large');
  return typeof body === 'string' ? body : err.message;
}

type EditorMode = 'quick' | 'full';
// v2: everybody lands in the full editor once; a choice stored before full became the default is dropped
export const MODE_KEY = 'oe_design_editor_mode_v2';
export const LEGACY_MODE_KEY = 'oe_design_editor_mode';
export function readEditorMode(): EditorMode {
  try {
    localStorage.removeItem(LEGACY_MODE_KEY);
    return localStorage.getItem(MODE_KEY) === 'quick' ? 'quick' : 'full';
  } catch { return 'full'; }
}
export function writeEditorMode(m: EditorMode): void {
  try { localStorage.setItem(MODE_KEY, m); } catch { /* private mode: the choice lasts for this page */ }
}

function Workspace({ projectId }: { projectId: string }) {
  const { t, i18n } = useTranslation();
  const qc = useQueryClient();
  const [payload, setPayload] = useState<(Payload & { fallback?: string }) | null>(null);
  const [bridge, setBridge] = useState<BridgeState | null>(null);
  // ?select=k1,k2 (from an estimate position or a BOQ row): those elements, selected as soon as the editor is open
  const [params] = useSearchParams();
  const [selection, setSelection] = useState<SelectedElement[]>(() => selectionFromUrl(params.get('select')));
  const pendingSelect = useRef(selection.length > 0);
  const [dirty, setDirty] = useState(false);
  const [draftState, setDraftState] = useState<DraftState>({ status: 'idle' });
  const [created, setCreated] = useState<RevisionView | null>(null);
  const link = useRef<BridgeHost | null>(null);
  // set once the editor reports it: an older editor keeps its own title row and the ERP bar adds nothing
  const [undo, setUndo] = useState<UndoState | null>(null);
  // language and theme follow the ERP while the editor is open (bridge `settings`)
  useEffect(() => {
    const tell = () => link.current?.settings(i18n.language, theme());
    tell();
    const seen = new MutationObserver(tell);
    seen.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    return () => seen.disconnect();
  }, [i18n.language]);
  const device = useDevice();
  const root = useRef<HTMLDivElement>(null);
  const height = useFillViewport(root);
  // Both ways to work stay on offer: the quick concept from the brief values, or the full editor on the same project.
  const [want, setWant] = useState<EditorMode>(readEditorMode);
  const choose = (m: EditorMode) => { setBridge(null); setWant(m); writeEditorMode(m); };

  // An install, update or removal changes the payload; unsaved edits in the open editor are saved before the switch.
  const generation = usePayloadGeneration();
  const [readAt, setReadAt] = useState(generation);
  useEffect(() => { if (!dirty) setReadAt(generation); }, [generation, dirty]);
  useEffect(() => {
    let live = true;
    void currentPayload().then((p) => { if (live) setPayload(p); });
    // the page itself is the strongest hint the editor will be wanted: finish a load the person agreed to
    if (readConsent() === 'yes') void startBackgroundLoad('yes');
    return () => { live = false; };
  }, [readAt]);
  // An install started from the settings runs on the server after the popover is closed: follow it here and switch
  // to the new bundle the moment it is unpacked (the previous version's files are gone by then), without a reload.
  const install = useQuery({
    queryKey: WEB_EDITOR_LOCAL_KEY, queryFn: fetchLocalWebEditorStatus, staleTime: 60_000,
    refetchInterval: (q) => (busy(q.state.data) ? 1000 : false),
  });
  const wasBusy = useRef(false);
  useEffect(() => {
    const now = busy(install.data);
    if (wasBusy.current && !now && install.data?.installed) forgetPayload();
    wasBusy.current = now;
  }, [install.data]);
  const installing = install.data && busy(install.data) ? statusLine(install.data, (k, o) => tr(t, k, o)) : null;
  useLeaveGuard(dirty || draftState.status === 'saving', tr(t, 'design.workspace.leave'));

  const project = useQuery({ queryKey: ['projects', projectId], queryFn: () => projectsApi.get(projectId) });
  const rights = useQuery({ queryKey: ['design-rights', projectId], queryFn: () => fetchRights(projectId) });
  const demoServer = useDemoServer();
  const draft = useQuery({ queryKey: ['design-draft', projectId], queryFn: () => fetchDraft(projectId) });
  const revs = useQuery({ queryKey: ['design-revisions', projectId], queryFn: () => fetchRevisions(projectId) });
  const mode: 'edit' | 'view' = rights.data?.can_edit && device === 'edit' ? 'edit' : 'view';
  const viewWhy = !rights.data || mode === 'edit' ? null
    // the public demo signs everyone in read-only: that, not the person's role, is why
    : !rights.data.can_edit ? tr(t, demoServer ? 'design.workspace.view_demo'
      : rights.data.edit === 'managers' ? 'design.workspace.view_rights' : 'design.workspace.view_role')
      : tr(t, 'design.workspace.view_device');

  const select = useCallback((els: SelectedElement[]) => setSelection(els), []);
  useEffect(() => {
    if (bridge?.status !== 'open' || !pendingSelect.current) return;
    pendingSelect.current = false;
    link.current?.select(selection);
  }, [bridge, selection]);
  // a turned tablet or changed rights: the editor learns its new mode
  useEffect(() => { void link.current?.reopen().catch(() => undefined); }, [mode]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (e.key !== 'Escape' || el?.closest('input,textarea,select,[role="dialog"]')) return;
      setSelection([]);
      link.current?.select([]);
    };
    // capture: the editor canvas stops Esc from bubbling once it has used it to cancel a tool
    document.addEventListener('keydown', key, true);
    return () => document.removeEventListener('keydown', key, true);
  }, []);

  const make = useMutation({
    mutationFn: () => makeRevision(projectId),
    onSuccess: (rev) => {
      setCreated(rev);
      setDraftState({ status: 'idle' });
      qc.setQueryData(['design-draft', projectId], null);
      void qc.invalidateQueries({ queryKey: ['design-revisions', projectId] });
      void qc.invalidateQueries({ queryKey: ['design-estimate', projectId] });
      void link.current?.reopen();
    },
  });

  // The editor is used when the bundle is there and the bridge did not refuse or fail; otherwise today's engine.
  const editorOn = payload?.kind === 'editor' && want === 'full' && bridge?.status !== 'refused' && bridge?.status !== 'failed';
  const engineLabel = !payload ? '' : editorOn && bridge?.status === 'open'
    ? tr(t, 'design.workspace.engine_editor', { version: bridge.editor.version })
    : editorOn ? tr(t, 'design.workspace.engine_starting') : tr(t, 'design.workspace.engine_simple_short');
  const engineHint = payload && !editorOn ? tr(t, 'design.workspace.engine_simple') : '';

  const tipNo = chainTip(revs.data ?? [])?.number ?? null;
  const head = draftHeader({ status: draftState.status, hasDraft: !!draft.data, dirty, tip: tipNo });
  const draftStatus = mode === 'view' ? null
    : head === 'saving' ? <><Loader2 size={14} className="animate-spin" aria-hidden />{tr(t, 'design.workspace.draft.saving')}</>
      : head === 'failed' && draftState.status === 'failed' ? <><CloudOff size={14} className="text-semantic-error" aria-hidden />{tr(t, 'design.workspace.draft.failed', { reason: draftState.reason })}</>
        : head === 'saved' && draft.data ? <><Check size={14} className="text-semantic-success" aria-hidden />{tr(t, 'design.workspace.draft.saved', { time: time(draftState.status === 'saved' ? draftState.at : draft.data.updated_at) })}</>
          : head === 'pending' ? <span className="text-content-secondary">{tr(t, 'design.workspace.draft.pending')}</span>
            : head === 'tip' ? <span className="text-content-tertiary">{tr(t, 'design.workspace.draft.none_since', { number: tipNo })}</span>
              : <span className="text-content-tertiary">{tr(t, 'design.workspace.draft.none')}</span>;

  const createButton = mode === 'edit' && editorOn ? (
    <Button variant="primary" icon={<GitCommitVertical size={16} aria-hidden />} loading={make.isPending} data-testid="create-revision"
      disabled={!draft.data || make.isPending || draftState.status === 'saving'}
      title={draft.data ? tr(t, 'design.workspace.create_hint') : tr(t, 'design.workspace.no_draft')}
      onClick={() => { setCreated(null); make.mutate(); }}>
      {tr(t, 'design.workspace.create_revision')}
    </Button>
  ) : null;

  // One compact row like the other full-bleed workspaces: project, engine and draft on the left, actions on the right.
  const header = (engineAction: ReactNode) => (
    <div className="shrink-0 border-b border-border-light bg-surface-primary px-3 py-1.5 sm:px-4" data-testid="workspace-header">
      <PageHeader
        srTitle={tr(t, 'design.editor.title')}
        subtitle={
          <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
            <span className="truncate font-medium text-content-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-oe-blue" tabIndex={-1} data-testid="workspace-title">
              {project.data?.name || tr(t, 'design.editor.title')}
            </span>
            <span className="truncate text-xs text-content-tertiary" data-testid="engine-label" title={engineHint || undefined}>{installing ?? engineLabel}</span>
            {editorOn && draftStatus && (
              <span role="status" aria-live="polite" data-testid="draft-status" className="flex items-center gap-1.5 text-xs text-content-secondary">
                {draftStatus}
              </span>
            )}
          </span>
        }
        actions={
          <>
            {payload?.kind === 'editor' && (
              <div role="group" aria-label={tr(t, 'design.workspace.mode_label')} data-testid="editor-mode"
                className="inline-flex h-8 items-stretch rounded-lg border border-border p-0.5">
                {(['full', 'quick'] as const).map((m) => (
                  // unsaved work in the full editor is not dropped by a switch: leave it to Save or Discard first
                  <button key={m} type="button" data-oe-segment aria-pressed={want === m} disabled={want !== m && dirty}
                    title={want !== m && dirty ? tr(t, 'design.workspace.leave') : undefined} onClick={() => choose(m)}
                    className={want === m
                      ? 'flex items-center rounded-sm bg-surface-secondary px-2.5 text-xs font-medium text-content-primary'
                      : 'flex items-center rounded-sm px-2.5 text-xs font-medium text-content-secondary hover:bg-surface-secondary hover:text-content-primary disabled:opacity-40'}>
                    {tr(t, `design.workspace.mode_${m}`)}
                  </button>
                ))}
              </div>
            )}
            {createButton}
            {engineAction}
            <Link to="/design/editor/desktop" data-testid="open-desktop" title={tr(t, 'design.workspace.desktop')}
              aria-label={tr(t, 'design.workspace.desktop')}
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-border bg-surface-primary text-content-secondary hover:bg-surface-secondary hover:text-content-primary">
              <Monitor size={16} aria-hidden />
            </Link>
            <WorkspaceSettings projectId={projectId} rights={rights.data} />
          </>
        }
      />
    </div>
  );

  const banners = (
    <>
      {viewWhy && <p className="border-b border-border-light bg-surface-secondary px-4 py-1.5 text-sm text-content-secondary" data-testid="view-why">{viewWhy}</p>}
      {created && (
        <p role="status" className="flex flex-wrap items-center gap-2 border-b border-border-light bg-semantic-success-bg px-4 py-1.5 text-sm" data-testid="revision-created">
          {tr(t, 'design.workspace.created', { number: created.number })}
          <Link className="text-oe-blue-text underline" to={`/design/acceptance?revision=${created.revision_id}`}>{tr(t, 'design.workspace.open_acceptance')}</Link>
        </p>
      )}
      {make.isError && <p role="alert" className="border-b border-border-light bg-semantic-error-bg px-4 py-1.5 text-sm" data-testid="revision-error">{revisionError(t, make.error)}</p>}
    </>
  );

  return (
    // full-bleed: the canvas runs edge to edge under the app header, like the DWG and BIM workspaces
    <div ref={root} className="-mx-4 -mt-4 -mb-4 flex flex-col overflow-hidden sm:-mx-7 md:-mb-24" style={{ height }}
      data-testid="editor-workspace" data-mode={mode}>
      {!payload ? (
        <>{header(null)}<div className="flex flex-1 items-center justify-center text-content-tertiary" aria-busy="true"><Loader2 className="animate-spin" aria-hidden /></div></>
      ) : editorOn ? (
        <>
          {header(undo && <EditorBar state={undo} run={(id) => link.current?.command(id)} />)}
          {banners}
          <EditorCanvas projectId={projectId} payload={payload} locale={i18n.language} mode={mode} rights={rights.data}
            starting={bridge?.status !== 'open'}
            onLink={(l) => { link.current = l; if (!l) setUndo(null); }} onState={setBridge} onUndo={setUndo} onSelect={select} onDirty={setDirty}
            onDraft={(d) => setDraftState(d)} selection={selection} draft={draft.data ?? null}
            onCreateRevision={() => {
              // the chat's Create revision is the same step as the button above, under the same conditions
              if (mode !== 'edit' || !draft.data || make.isPending || draftState.status === 'saving') return;
              setCreated(null);
              make.mutate();
            }} />
        </>
      ) : (
        <EngineMode projectId={projectId} header={header} banners={banners} selection={selection} onSelect={select}
          canEdit={mode === 'edit'} notice={bridge?.status === 'refused' || bridge?.status === 'failed'
            ? tr(t, bridge.status === 'refused' ? 'design.workspace.bridge_refused' : 'design.workspace.bridge_failed') : null} />
      )}
    </div>
  );
}

/* ── Today's engine: brief values + live 3D; Create revision = server build ── */

const FORM_KEY = 'ddc-design-workspace-form-open';
/** The parameters panel starts open only where the model still gets most of the width; the person's choice wins. */
function readFormOpen(): boolean {
  try {
    const v = globalThis.localStorage?.getItem(FORM_KEY);
    if (v === '1' || v === '0') return v === '1';
  } catch { /* storage blocked */ }
  return typeof window === 'undefined' || window.innerWidth >= 1600;
}
function writeFormOpen(open: boolean) {
  try { globalThis.localStorage?.setItem(FORM_KEY, open ? '1' : '0'); } catch { /* storage blocked */ }
}

function EngineMode({ projectId, header, banners, selection, onSelect, canEdit, notice }: {
  projectId: string; header: (action: ReactNode) => ReactNode; banners: ReactNode; selection: SelectedElement[];
  onSelect: (s: SelectedElement[]) => void; canEdit: boolean; notice: string | null;
}) {
  const { t } = useTranslation();
  // one editor state for the form, the preview and the button
  const ed = useModelEditor(projectId);
  const ai = useQuery({ queryKey: ['ai-settings'], queryFn: fetchAiSettings, staleTime: 60_000 });
  const revs = useQuery({ queryKey: ['design-revisions', projectId], queryFn: () => fetchRevisions(projectId) });
  // Unchanged values: the real model of the newest in-play revision; the simplified preview only shows changes.
  const tip = chainTip(revs.data ?? []);
  const tipModel = ed.changed === 0 && tip?.bim_model_id ? { ...tip, bim_model_id: tip.bim_model_id } : null;
  const { m } = ed;
  const doc = ed.brief.data ?? null;
  const noDesign = ed.brief.isSuccess && doc === null && revs.isSuccess && !tip?.bim_model_id;
  const [formOpen, setFormOpen] = useState(() => readFormOpen());
  const formToggle = useRef<HTMLButtonElement>(null);
  const moveFocus = useRef(false);
  const setForm = (open: boolean) => { moveFocus.current = true; setFormOpen(open); writeFormOpen(open); };
  useEffect(() => {
    if (moveFocus.current) { moveFocus.current = false; (formOpen ? document.getElementById('form-close') : formToggle.current)?.focus(); }
  }, [formOpen]);
  const action = ed.loading || !canEdit ? null : (
    <span className="flex items-center gap-2">
      <Button size="sm" icon={<GitCommitVertical size={14} aria-hidden />} loading={ed.start.isPending} data-testid="create-revision"
        title={ed.blocked ?? tr(t, 'design.workspace.draft.engine')} data-hint="draft-status"
        disabled={ed.active || ed.blocked !== null || ed.invalid || !ed.view} onClick={() => ed.start.mutate()}>
        {tr(t, 'design.workspace.create_revision')}
      </Button>
      {ed.mine && ACTIVE.includes(ed.mine.status) && (
        <progress className="h-1.5 w-20" max={1} value={ed.mine.progress} aria-label={m('design.model.generate')} />
      )}
      {ed.mine?.status === 'done' && ed.mine.revision_id && (
        <Link className="text-sm text-oe-blue hover:underline" data-testid="saved-link" to={`/design/acceptance?revision=${ed.mine.revision_id}`}>
          {m('design.model.open_acceptance')}
        </Link>
      )}
      {ed.startError && <span role="alert" className="text-xs text-semantic-error">{ed.startError}</span>}
    </span>
  );
  return (
    <>
      {header(action)}
      {banners}
      {notice && <p role="alert" className="border-b border-border-light bg-semantic-warning-bg px-4 py-1.5 text-sm" data-testid="bridge-fallback">{notice}</p>}
      {ed.blocked && canEdit && !ed.loading && <p className="px-4 pt-2 text-xs text-content-secondary" data-testid="blocked-why">{ed.blocked}</p>}
      <div className={`grid min-h-0 flex-1 grid-cols-1 gap-3 overflow-auto p-3 lg:overflow-hidden ${!canEdit
        ? 'lg:grid-cols-[minmax(0,1fr)_minmax(260px,300px)]'
        : formOpen ? 'lg:grid-cols-[280px_minmax(0,1fr)_minmax(260px,300px)]' : 'lg:grid-cols-[40px_minmax(0,1fr)_minmax(260px,300px)]'}`}>
        {canEdit && !formOpen && (
          <button ref={formToggle} type="button" onClick={() => setForm(true)} data-testid="form-open" aria-expanded={false}
            aria-controls="workspace-left" title={tr(t, 'design.workspace.form.open')}
            className="order-2 flex items-center justify-center gap-2 rounded-lg border border-border-light py-2 text-sm text-content-secondary hover:bg-surface-secondary hover:text-content-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-oe-blue lg:order-none lg:flex-col lg:justify-start lg:py-3">
            <PanelLeftOpen size={16} aria-hidden />
            <span className="lg:[writing-mode:vertical-rl]">{tr(t, 'design.workspace.form.title')}</span>
          </button>
        )}
        {canEdit && formOpen && (
          <div id="workspace-left" className="order-2 flex min-w-0 flex-col gap-4 lg:order-none lg:overflow-auto" data-testid="workspace-left">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-xs font-semibold uppercase tracking-wide text-content-tertiary">{tr(t, 'design.workspace.form.title')}</h2>
              <button id="form-close" type="button" onClick={() => setForm(false)} data-testid="form-close" aria-expanded aria-controls="workspace-left"
                aria-label={tr(t, 'design.workspace.form.close')} title={tr(t, 'design.workspace.form.close')}
                className="rounded p-1 text-content-secondary hover:bg-surface-secondary hover:text-content-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-oe-blue">
                <PanelLeftClose size={16} aria-hidden />
              </button>
            </div>
            <AiBriefBox projectId={projectId} brief={doc} aiReady={aiConfigured(ai.data)} />
            {ed.view?.typology ? <ModelForm ed={ed} compact /> : (
              <p className="text-sm text-content-secondary">
                {tr(t, 'design.workspace.brief_first')}{' '}
                <Link className="text-oe-blue-text underline" to="/design/brief">{tr(t, 'design.brief.title')}</Link>
              </p>
            )}
          </div>
        )}
        <div className="order-1 flex min-h-[60dvh] min-w-0 flex-col lg:order-none lg:min-h-0" data-testid="workspace-canvas">
          {tipModel ? (
            <TipModel projectId={projectId} revision={tipModel} onSelect={(el) => onSelect(el ? [el] : [])} />
          ) : noDesign || ed.modelFailed ? (
            // without a brief nothing can be built: say so instead of a preview that never starts
            <div className="flex flex-1 flex-col items-center justify-center gap-2 p-6 text-center" data-testid="no-design">
              <p className="text-sm text-content-secondary">
                {tr(t, ed.modelFailed ? 'design.workspace.model_failed' : 'design.workspace.no_design')}
              </p>
              {noDesign && (
                <Link className="text-sm font-medium text-oe-blue-text underline" to="/design/brief" data-testid="no-design-brief">
                  {tr(t, 'design.workspace.write_brief')}
                </Link>
              )}
            </div>
          ) : ed.preview.status === 'off' ? (
            <p className="p-3 text-sm text-content-secondary">{tr(t, 'design.workspace.no_engine')}</p>
          ) : (
            <ModelPreview projectId={projectId} state={ed.preview} genOff={ed.genOff} tall onSelect={(el) => onSelect(el ? [el] : [])} />
          )}
        </div>
        <div className="order-3 min-w-0 lg:order-none lg:overflow-auto"><SelectionPanel projectId={projectId} selection={selection} /></div>
      </div>
    </>
  );
}

/* ── The browser editor, over the bridge ─────────────────────────────── */

const BAR: { id: HostCommand; icon: typeof Undo2; key: string }[] = [
  { id: 'edit.undo', icon: Undo2, key: 'undo' }, { id: 'edit.redo', icon: Redo2, key: 'redo' },
  { id: 'file.import', icon: FileInput, key: 'import' }, { id: 'app.palette', icon: Search, key: 'search' },
  { id: 'mgr.settings', icon: SlidersHorizontal, key: 'settings' }, { id: 'app.help', icon: CircleHelp, key: 'help' },
];

/** The editor's title row, carried by the ERP bar: one bar above the canvas instead of two. */
function EditorBar({ state, run }: { state: UndoState; run: (id: HostCommand) => void }) {
  const { t } = useTranslation();
  return (
    <span role="toolbar" aria-label={tr(t, 'design.workspace.bar.label')} data-testid="editor-bar" className="flex items-center gap-0.5">
      {BAR.map(({ id, icon: Icon, key }) => {
        const off = (id === 'edit.undo' && !state.undo) || (id === 'edit.redo' && !state.redo);
        const label = tr(t, `design.workspace.bar.${key}`);
        return (
          <button key={id} type="button" data-testid={`bar-${key}`} aria-label={label} title={label} disabled={off}
            onClick={() => run(id)}
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-content-secondary hover:bg-surface-secondary hover:text-content-primary disabled:opacity-40 disabled:hover:bg-transparent">
            <Icon size={16} aria-hidden />
          </button>
        );
      })}
    </span>
  );
}

const SIDE_KEY = 'oe_design_editor_side_open';
/** The selection and estimate panel starts open; folding it gives the canvas the full width, and the choice is kept. */
function readSideOpen(): boolean {
  try { return globalThis.localStorage?.getItem(SIDE_KEY) !== '0'; } catch { return true; }
}
function writeSideOpen(open: boolean) {
  try { globalThis.localStorage?.setItem(SIDE_KEY, open ? '1' : '0'); } catch { /* storage blocked */ }
}

function EditorCanvas({ projectId, payload, locale, mode, rights, starting, onLink, onState, onUndo, onSelect, onDirty, onDraft, selection, draft, onCreateRevision }: {
  projectId: string; payload: Extract<Payload, { kind: 'editor' }>; locale: string; mode: 'edit' | 'view';
  /** Until the editor answers: its engine (tens of MB the first time) is still loading. */
  starting: boolean;
  rights: DesignRights | undefined; onLink: (l: BridgeHost | null) => void;
  onState: (s: BridgeState) => void; onUndo: (s: UndoState) => void; onSelect: (s: SelectedElement[]) => void; onDirty: (d: boolean) => void;
  onDraft: (d: DraftState) => void; selection: SelectedElement[]; draft: DraftView | null;
  onCreateRevision: () => void;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  // the bridge lives as long as the bundle: it reaches the page's current step through this ref
  const actions = useRef({ createRevision: onCreateRevision });
  actions.current.createRevision = onCreateRevision;
  const qc = useQueryClient();
  const host = useRef<HTMLDivElement>(null);
  const [aiAsk, setAiAsk] = useState<{ text: string; resolve: (o: AiOutcome) => void } | null>(null);
  const brief = useQuery({ queryKey: ['design-brief', projectId], queryFn: () => fetchBrief(projectId) });
  const ai = useQuery({ queryKey: ['ai-settings'], queryFn: fetchAiSettings, staleTime: 60_000 });
  const revs = useQuery({ queryKey: ['design-revisions', projectId], queryFn: () => fetchRevisions(projectId) });
  const imported = revs.data ? importOnlyTip(revs.data) : null;
  const [sideOpen, setSideOpen] = useState(readSideOpen);
  const setSide = (open: boolean) => { setSideOpen(open); writeSideOpen(open); };
  // what open() reads changes with the device and the rights; the bridge itself stays connected
  const live = useRef({ mode, rights, locale, label: '' });
  live.current = { mode, rights, locale, label: tr(t, 'design.editor.title') };

  const open = useCallback(async () => {
    const [project, revisions, doc, aiSettings, mine, choice, erp] = await Promise.all([
      qc.fetchQuery({ queryKey: ['projects', projectId], queryFn: () => projectsApi.get(projectId) }),
      fetchRevisions(projectId), fetchBrief(projectId), fetchAiSettings(), fetchDraft(projectId),
      fetchAiChoice().catch(() => null), fetchEditorErp(projectId).catch(() => null),
    ]);
    const p = project as { id: string; name: string };
    const { mode: md, rights: r, locale: lc } = live.current;
    return openMessage({
      project: { id: p.id ?? projectId, name: p.name ?? '' }, brief: doc, revisions, draft: mine,
      locale: lc, theme: theme(), mode: md, canEdit: !!r?.can_edit, canAccept: !!r?.can_accept,
      // a server-side key (environment) counts too: the server names the model it would use
      ai: aiConfigured(aiSettings) || !!choice?.model_in_use,
      aiModel: choice?.model_in_use ?? null,
      erpRead: erp?.read ?? null,
    });
  }, [projectId, qc]);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    let stopped = false;
    void (async () => {
      try {
        let port;
        if (payload.entryUrl.endsWith('.html')) {
          const frame = document.createElement('iframe');
          frame.setAttribute('sandbox', 'allow-scripts');
          frame.className = 'h-full w-full border-0';
          frame.title = live.current.label;
          port = framePort(frame);
          frame.src = payload.entryUrl;
          el.appendChild(frame);
        } else {
          const mod = (await import(/* @vite-ignore */ payload.entryUrl)) as EditorModule;
          port = await modulePort(mod, el);
        }
        if (stopped) { port.close(); return; }
        onLink(connectBridge(port, {
          open,
          save: async (bytes) => {
            onDraft({ status: 'saving' });
            try {
              const d = await saveDraft(projectId, bytes);
              qc.setQueryData(['design-draft', projectId], d);
              onDraft({ status: 'saved', at: d.updated_at });
              return { revision_id: d.revision_id, updated_at: d.updated_at, element_count: d.element_count };
            } catch (e) {
              onDraft({ status: 'failed', reason: bridgeError(e).message });
              throw e;
            }
          },
          ai: (text) => new Promise<AiOutcome>((resolve) => setAiAsk({ text, resolve })).then((o) => ({
            status: o.status, ...(o.brief_version ? { brief_version: o.brief_version } : {}),
            ...(o.brief ? { brief: o.brief as unknown as Record<string, unknown> } : {}),
            ...(o.confirmed ? { confirmed: o.confirmed } : {}),
          })),
          aiChat: (request) => designAiChat(projectId, request),
          readFile: async (path) => {
            if (path === DRAFT_FILE) return readDraftPackage(projectId);
            const tip = chainTip(await fetchRevisions(projectId));
            if (!tip) throw new Error('no revision');
            return readRevisionFile(tip.revision_id, path);
          },
          select: onSelect,
          dirty: onDirty,
          state: onState,
          undo: onUndo,
          erp: (q) => queryEditorErp(projectId, { ...q, locale: live.current.locale }),
          createRevision: () => actions.current.createRevision(),
          aiSetup: () => navigate('/settings?tab=ai'),
        }));
      } catch (e) {
        onState({ status: 'failed', reason: e instanceof Error ? e.message : String(e) });
      }
    })();
    return () => {
      stopped = true;
      onLink(null);
      el.replaceChildren();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- one bridge per bundle and project
  }, [payload.entryUrl, projectId]);

  return (
    <>
    {imported && !draft && (
      <p role="status" data-testid="imported-tip" className="flex flex-wrap items-center gap-x-2 border-b border-border-light bg-surface-secondary px-4 py-1.5 text-sm text-content-secondary">
        {tr(t, 'design.workspace.imported_tip', { number: imported.number })}
        <Link className="text-oe-blue-text underline" to="/design/revisions">{tr(t, 'design.workspace.imported_tip_link')}</Link>
      </p>
    )}
    <div className={`grid min-h-0 flex-1 grid-cols-1 overflow-auto lg:overflow-hidden ${sideOpen ? 'lg:grid-cols-[minmax(0,1fr)_288px] 2xl:grid-cols-[minmax(0,1fr)_320px]' : 'lg:grid-cols-[minmax(0,1fr)_40px]'}`}>
      {/* the editor keeps Tab for its own tools: F6 leaves it for the side panel, Shift+F6 for the page header */}
      <div className="relative min-h-[60dvh] min-w-0 overflow-hidden focus-within:outline focus-within:outline-1 focus-within:-outline-offset-1 focus-within:outline-oe-blue/50 lg:min-h-0"
        onKeyDownCapture={(e) => {
          if (e.key !== 'F6') return;
          e.preventDefault();
          e.stopPropagation();
          const to = document.querySelector<HTMLElement>(e.shiftKey ? '[data-testid="workspace-title"]' : '[data-testid="selection-panel"]');
          to?.focus();
        }}>
        <div ref={host} className="h-full w-full" data-testid="editor-host" role="region" aria-label={tr(t, 'design.editor.title')}
          aria-describedby="editor-keys" />
        <p id="editor-keys" className="sr-only">{tr(t, 'design.workspace.keys_hint')}</p>
        {starting && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center gap-2 text-sm text-content-secondary"
            role="status" aria-busy="true" data-testid="editor-starting">
            <Loader2 size={16} className="animate-spin" aria-hidden />{tr(t, 'design.workspace.engine_starting')}
          </div>
        )}
        {aiAsk && (
          <div className="absolute inset-y-0 start-0 w-[min(340px,100%)] overflow-auto border-e border-border-light bg-surface-primary p-3 shadow-lg" role="dialog"
            aria-label={tr(t, 'design.workspace.ai.title')} aria-modal="false">
            <AiBriefBox projectId={projectId} brief={brief.data ?? null} aiReady={aiConfigured(ai.data)} initialText={aiAsk.text}
              onDone={(o) => { aiAsk.resolve(o); setAiAsk(null); }} />
          </div>
        )}
      </div>
      {sideOpen ? (
        <div id="workspace-side" className="flex min-w-0 flex-col border-t border-border-light bg-surface-primary lg:overflow-hidden lg:border-s lg:border-t-0" data-testid="workspace-side">
          <div className="hidden shrink-0 justify-end px-2 pt-2 lg:flex">
            <Button variant="ghost" size="sm" icon={<PanelRightClose size={14} aria-hidden />} data-testid="side-close"
              aria-expanded aria-controls="workspace-side" aria-label={tr(t, 'design.workspace.side_hide')} title={tr(t, 'design.workspace.side_hide')}
              onClick={() => setSide(false)} />
          </div>
          <div className="min-h-0 flex-1 p-3 pt-1 lg:overflow-auto"><SelectionPanel projectId={projectId} selection={selection} draft={draft} /></div>
        </div>
      ) : (
        <div className="hidden border-s border-border-light bg-surface-primary pt-2 lg:flex lg:flex-col lg:items-center">
          <Button variant="ghost" size="sm" icon={<PanelRightOpen size={14} aria-hidden />} data-testid="side-open"
            aria-expanded={false} aria-controls="workspace-side" aria-label={tr(t, 'design.workspace.side_show')} title={tr(t, 'design.workspace.side_show')}
            onClick={() => setSide(true)} />
        </div>
      )}
    </div>
    </>
  );
}
