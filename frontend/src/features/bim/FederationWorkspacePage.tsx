// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Federation coordination workspace: the federated 3D scene with its saved
 * versions, per-model look, alignment check, update notices, issues (BCF) and
 * clash runs side by side.
 *
 * Route: /bim/federations/:federationId
 *   ?topic=<bcf guid>  open an issue (restores camera and the models it saw)
 *   ?clash=<run>&result=<id>  focus a clash result
 *   ?version=<n>  show a saved federation version instead of the live set
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { fmtList } from '@/shared/lib/formatters';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { Button } from '@/shared/ui';
import { PageHeader } from '@/shared/ui/PageHeader';
import { useToastStore } from '@/stores/useToastStore';
import { bcfApi } from '@/features/bcf';
import type { Topic } from '@/features/bcf/api';
import { clashApi, type ClashResult } from '@/features/clash/api';

import { FederatedViewer, type FederatedViewerHandle } from './FederatedViewer';
import type { FederatedViewerScene, FederatedPickResult } from './FederatedViewerScene';
import {
  actionableUpdates,
  buildWorkspaceLink,
  cameraStateFromBcf,
  clashMarkers,
  compositionForContext,
  compositionFromVersion,
  describeContext,
  issueMarkers,
  parseWorkspaceLink,
  planRestore,
  updateLabel,
  type FederationContext,
} from './federationWorkspace';
import { federationWorkspaceApi as api } from './federationWorkspaceApi';
import type { FederationMemberLite } from './useFederatedGeometryLoader';

type Tab = 'models' | 'versions' | 'issues' | 'clashes';

const KEY = 'bim-fed-workspace';

export function FederationWorkspacePage() {
  const { t } = useTranslation();
  const { federationId = '' } = useParams<{ federationId: string }>();
  const [search, setSearch] = useSearchParams();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const link = useMemo(() => parseWorkspaceLink(search), [search]);

  const viewerRef = useRef<FederatedViewerHandle>(null);
  const [scene, setScene] = useState<FederatedViewerScene | null>(null);
  const [tab, setTab] = useState<Tab>('models');
  const [picked, setPicked] = useState<FederatedPickResult | null>(null);
  const [override, setOverride] = useState<FederationMemberLite[] | null>(null);
  const [openTopic, setOpenTopic] = useState<string | null>(null);
  const [runId, setRunId] = useState<string | null>(link.clashRun ?? null);
  const [resultId, setResultId] = useState<string | null>(link.clashResult ?? null);
  const [title, setTitle] = useState('');
  const [versionLabel, setVersionLabel] = useState('');

  const fail = useCallback(
    (e: unknown) =>
      addToast({
        type: 'error',
        title: t('federation_workspace.error', { defaultValue: 'Action failed' }),
        message: e instanceof Error ? e.message : undefined,
      }),
    [addToast, t],
  );

  const detailQ = useQuery({
    queryKey: [KEY, federationId, 'detail'],
    queryFn: () => api.detail(federationId),
    enabled: !!federationId,
  });
  const detail = detailQ.data;
  const projectId = detail?.project_id ?? '';
  const refreshLive = () => qc.invalidateQueries({ queryKey: [KEY, federationId] });

  const updatesQ = useQuery({
    queryKey: [KEY, federationId, 'updates'],
    queryFn: () => api.updates(federationId),
    enabled: !!federationId,
  });
  const alignQ = useQuery({
    queryKey: [KEY, federationId, 'alignment'],
    queryFn: () => api.alignment(federationId),
    enabled: !!federationId,
  });
  const versionsQ = useQuery({
    queryKey: [KEY, federationId, 'versions'],
    queryFn: () => api.versions(federationId),
    enabled: !!federationId,
  });
  const topicsQ = useQuery({
    queryKey: [KEY, federationId, 'topics', projectId],
    queryFn: () => bcfApi.listTopics(projectId, { limit: 200 }),
    enabled: !!projectId,
  });
  const runsQ = useQuery({
    queryKey: [KEY, federationId, 'runs'],
    queryFn: () => api.clashRuns(federationId),
    enabled: !!federationId,
  });
  const resultsQ = useQuery({
    queryKey: [KEY, federationId, 'results', runId],
    queryFn: () => clashApi.listResults(projectId, runId as string, { limit: 200 }),
    enabled: !!projectId && !!runId,
  });

  const topics = useMemo(
    () =>
      (topicsQ.data ?? []).filter(
        (tp) =>
          (tp.federation_context as { federation_id?: string } | null | undefined)
            ?.federation_id === federationId,
      ),
    [topicsQ.data, federationId],
  );

  /* ── Version view: ?version=n shows the saved composition ── */
  const versionQ = useQuery({
    queryKey: [KEY, federationId, 'version', link.version],
    queryFn: () => api.version(federationId, link.version as number),
    enabled: !!federationId && link.version !== null,
  });
  const versionRows = useMemo(
    () => (versionQ.data ? compositionFromVersion(federationId, versionQ.data.composition) : null),
    [versionQ.data, federationId],
  );
  const composition = versionRows ?? override;

  /* ── Markers ── */
  useEffect(() => {
    if (!scene) return;
    const centre = scene.getContentCentre();
    const pins = [
      ...issueMarkers(
        topics.map((tp) => ({
          guid: tp.guid,
          camera: tp.viewpoints[0]?.perspective_camera ?? null,
          federationId,
        })),
        federationId,
        centre,
        openTopic,
      ),
      ...clashMarkers(
        (resultsQ.data?.items ?? []).map((r) => ({ id: r.id, cx: r.cx, cy: r.cy, cz: r.cz })),
        detail?.origin_offset,
        resultId,
      ),
    ];
    scene.setMarkers(pins);
  }, [scene, topics, resultsQ.data, detail?.origin_offset, openTopic, resultId, federationId, composition]);

  const focusClash = useCallback(
    (r: ClashResult) => {
      setResultId(r.id);
      scene?.selectByKeys([r.a_stable_id, r.b_stable_id]);
      const o = detail?.origin_offset ?? {};
      scene?.focusOnPoint({ x: r.cx + (o.x ?? 0), y: r.cz + (o.y ?? 0), z: -r.cy + (o.z ?? 0) }, 8);
    },
    [scene, detail?.origin_offset],
  );

  useEffect(() => {
    if (!scene) return;
    scene.setOnMarkerPick((id) => {
      if (id.startsWith('issue:')) void openIssue(id.slice(6));
      if (id.startsWith('clash:')) {
        const r = resultsQ.data?.items.find((x) => x.id === id.slice(6));
        if (r) focusClash(r);
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scene, resultsQ.data, focusClash, topics]);

  /* ── Open an issue: load the models it saw, then restore its camera ── */
  const pendingCamera = useRef<Topic | null>(null);
  const applyCamera = useCallback(() => {
    const tp = pendingCamera.current;
    if (!tp || !scene) return;
    const cam = cameraStateFromBcf(tp.viewpoints[0]?.perspective_camera ?? null, scene.getContentCentre());
    if (cam) scene.setCameraState(cam);
    const ids = tp.viewpoints[0]?.element_stable_ids ?? [];
    if (ids.length) scene.selectByKeys(ids);
    pendingCamera.current = null;
  }, [scene]);

  async function openIssue(guid: string) {
    try {
      const tp = await bcfApi.getTopic(projectId, guid);
      const ctx = tp.federation_context as FederationContext | null | undefined;
      const live = detail?.members ?? [];
      const plan = planRestore(ctx, live);
      setOverride(plan.mode === 'historic' && ctx ? compositionForContext(ctx, live) : null);
      setOpenTopic(guid);
      pendingCamera.current = tp;
      setTab('issues');
      // The models may still be streaming in; retry until they have arrived.
      for (const ms of [50, 800, 2500]) window.setTimeout(applyCamera, ms);
    } catch (e) {
      fail(e);
    }
  }

  const deepLinkDone = useRef(false);
  useEffect(() => {
    if (deepLinkDone.current || !scene || !detail || !link.topic) return;
    deepLinkDone.current = true;
    void openIssue(link.topic);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scene, detail, link.topic]);

  const clashLinkDone = useRef(false);
  useEffect(() => {
    if (clashLinkDone.current || !scene || !link.clashResult || !resultsQ.data) return;
    const r = resultsQ.data.items.find((x) => x.id === link.clashResult);
    if (!r) return;
    clashLinkDone.current = true;
    setTab('clashes');
    focusClash(r);
  }, [scene, link.clashResult, resultsQ.data, focusClash]);

  /* ── Mutations ── */
  const patchM = useMutation({
    mutationFn: (v: { modelId: string; body: Parameters<typeof api.patchMember>[2] }) =>
      api.patchMember(federationId, v.modelId, v.body),
    onSuccess: refreshLive,
    onError: fail,
  });
  const switchM = useMutation({
    mutationFn: (v: { modelId: string; target: string | null }) =>
      api.switchMember(federationId, v.modelId, v.target),
    onSuccess: () => {
      addToast({ type: 'success', title: t('federation_workspace.switched', { defaultValue: 'Model switched to the new version' }) });
      refreshLive();
    },
    onError: fail,
  });
  const saveVersionM = useMutation({
    mutationFn: () => api.saveVersion(federationId, { label: versionLabel || undefined }),
    onSuccess: () => {
      setVersionLabel('');
      refreshLive();
    },
    onError: fail,
  });
  const restoreM = useMutation({
    mutationFn: (n: number) => api.restoreVersion(federationId, n),
    onSuccess: () => {
      setSearch({});
      refreshLive();
    },
    onError: fail,
  });
  const clashM = useMutation({
    mutationFn: () => api.runClash(federationId, { clash_type: 'both' }),
    onSuccess: (run) => {
      setRunId(run.id);
      setTab('clashes');
      refreshLive();
    },
    onError: fail,
  });
  const raiseM = useMutation({
    mutationFn: async () => {
      if (!scene) throw new Error('scene');
      const ctx = await api.context(federationId);
      const cam = scene.getCameraState();
      const d = {
        x: cam.target.x - cam.position.x,
        y: cam.target.y - cam.position.y,
        z: cam.target.z - cam.position.z,
      };
      const n = Math.hypot(d.x, d.y, d.z) || 1;
      const context = ctx as unknown as Record<string, unknown>;
      const topic = await bcfApi.createTopic(projectId, {
        title,
        federation_context: context,
      });
      await bcfApi.addViewpoint(projectId, topic.guid, {
        perspective_camera: {
          camera_view_point: cam.position,
          camera_direction: { x: d.x / n, y: d.y / n, z: d.z / n },
          camera_up_vector: cam.up,
          field_of_view: cam.fov,
        },
        element_stable_ids: picked?.elementKey ? [picked.elementKey] : [],
        federation_context: context,
      });
      return topic;
    },
    onSuccess: (tp) => {
      setTitle('');
      setOpenTopic(tp.guid);
      void qc.invalidateQueries({ queryKey: [KEY, federationId, 'topics'] });
    },
    onError: fail,
  });

  const updates = actionableUpdates(updatesQ.data?.updates ?? []);
  const noticeOnly = (updatesQ.data?.updates ?? []).filter((u) => u.target_model_id === null);
  const align = alignQ.data;
  const members = detail?.members ?? [];
  const viewingHistory = composition !== null;

  const tabBtn = (id: Tab, label: string) => (
    <button
      key={id}
      type="button"
      role="tab"
      aria-selected={tab === id}
      onClick={() => setTab(id)}
      className={`px-3 py-1.5 text-sm ${tab === id ? 'border-b-2 border-oe-blue text-content-primary' : 'text-content-secondary'}`}
    >
      {label}
    </button>
  );

  return (
    <div className="flex h-[calc(100vh-6.5rem)] flex-col gap-2">
      <PageHeader
        srTitle={t('nav.bim_federations', { defaultValue: 'BIM Federations' })}
        subtitle={detail?.name ?? ''}
        actions={
          <Link to="/bim/federations" className="text-sm text-oe-blue">
            {t('federation_workspace.back', { defaultValue: 'Federations' })}
          </Link>
        }
      />
      <div className="flex flex-wrap items-center gap-3">
        {viewingHistory && (
          <span className="rounded bg-surface-secondary px-2 py-0.5 text-xs text-content-secondary">
            {link.version
              ? t('federation_workspace.viewing_version', { defaultValue: 'Viewing saved version {{n}}', n: link.version })
              : t('federation_workspace.viewing_issue_models', { defaultValue: 'Showing the models this issue was raised against' })}
            {' - '}
            <button
              type="button"
              className="text-oe-blue"
              onClick={() => {
                setOverride(null);
                setSearch({});
              }}
            >
              {t('federation_workspace.back_to_live', { defaultValue: 'back to current' })}
            </button>
          </span>
        )}
        {align && align.state === 'warning' && (
          <span className="rounded bg-surface-secondary px-2 py-0.5 text-xs text-semantic-error" role="status">
            {t('federation_workspace.alignment_warning', { defaultValue: 'Models may not share an origin' })}
          </span>
        )}
      </div>

      {(updates.length > 0 || noticeOnly.length > 0) && (
        <div className="rounded border border-border-light bg-surface-secondary p-2 text-sm" role="status">
          <strong>{t('federation_workspace.update_available', { defaultValue: 'Update available' })}</strong>
          {updates.map((u) => (
            <div key={u.member_id} className="mt-1 flex items-center gap-2">
              <span>{updateLabel(u)}</span>
              <Button
                size="sm"
                variant="secondary"
                disabled={switchM.isPending}
                onClick={() => switchM.mutate({ modelId: u.current_model_id, target: u.target_model_id })}
              >
                {t('federation_workspace.switch', { defaultValue: 'Switch' })}
              </Button>
            </div>
          ))}
          {noticeOnly.map((u) => (
            <div key={u.member_id} className="mt-1 text-content-secondary">
              {u.current_model_name}
              {u.cde_revision_code ? ` ${u.cde_revision_code}` : ''}{' - '}
              {t('federation_workspace.awaiting_conversion', {
                defaultValue: 'published, waiting for a model converted from it',
              })}
            </div>
          ))}
          <p className="mt-1 text-xs text-content-tertiary">
            {t('federation_workspace.issues_keep_version', {
              defaultValue: 'Existing issues keep the version they were raised against.',
            })}
          </p>
        </div>
      )}

      <div className="flex min-h-0 flex-1 gap-3">
        <div className="min-w-0 flex-1 rounded border border-border-light">
          {federationId && (
            <FederatedViewer
              ref={viewerRef}
              federationId={federationId}
              composition={composition}
              onPick={setPicked}
              onSceneChange={(s) => {
                setScene(s);
                if (s) window.setTimeout(applyCamera, 800);
              }}
            />
          )}
        </div>

        <aside className="flex w-96 shrink-0 flex-col rounded border border-border-light">
          <div role="tablist" className="flex border-b border-border-light">
            {tabBtn('models', t('federation_workspace.tab_models', { defaultValue: 'Models' }))}
            {tabBtn('versions', t('federation_workspace.tab_versions', { defaultValue: 'Versions' }))}
            {tabBtn('issues', t('federation_workspace.tab_issues', { defaultValue: 'Issues' }))}
            {tabBtn('clashes', t('federation_workspace.tab_clashes', { defaultValue: 'Clashes' }))}
          </div>
          <div className="min-h-0 flex-1 overflow-auto p-3 text-sm">
            {tab === 'models' && (
              <ul className="space-y-3">
                {members.map((m) => {
                  const flags = align?.members.find((a) => a.bim_model_id === m.bim_model_id)?.flags ?? [];
                  return (
                    <li key={m.id} className="space-y-1">
                      <div className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={m.visible}
                          aria-label={t('federation_workspace.visible', { defaultValue: 'Visible' })}
                          onChange={(e) => patchM.mutate({ modelId: m.bim_model_id, body: { visible: e.target.checked } })}
                        />
                        <span className="min-w-0 flex-1 truncate">{m.discipline}</span>
                        <input
                          type="color"
                          value={m.color_hint ?? '#808080'}
                          aria-label={t('federation_workspace.colour', { defaultValue: 'Colour' })}
                          onChange={(e) => patchM.mutate({ modelId: m.bim_model_id, body: { color_hint: e.target.value } })}
                        />
                        <select
                          value={m.pin_mode ?? 'pinned'}
                          aria-label={t('federation_workspace.pin_mode', { defaultValue: 'Version' })}
                          onChange={(e) =>
                            patchM.mutate({ modelId: m.bim_model_id, body: { pin_mode: e.target.value as 'pinned' | 'latest' } })
                          }
                        >
                          <option value="pinned">{t('federation_workspace.pin_pinned', { defaultValue: 'Pinned' })}</option>
                          <option value="latest">{t('federation_workspace.pin_latest', { defaultValue: 'Latest' })}</option>
                        </select>
                      </div>
                      <input
                        type="range"
                        min={0.05}
                        max={1}
                        step={0.05}
                        value={m.opacity ?? 1}
                        aria-label={t('federation_workspace.opacity', { defaultValue: 'Opacity' })}
                        className="w-full"
                        onChange={(e) => patchM.mutate({ modelId: m.bim_model_id, body: { opacity: Number(e.target.value) } })}
                      />
                      {m.cde_revision_code && (
                        <div className="text-xs text-content-tertiary">
                          {t('federation_workspace.cde_revision', { defaultValue: 'CDE revision' })}: {m.cde_revision_code}
                        </div>
                      )}
                      {flags.length > 0 && (
                        <div className="text-xs text-semantic-error">
                          {fmtList(flags.map((f) => t(`federation_workspace.flag_${f}`, { defaultValue: f.replace(/_/g, ' ') })))}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}

            {tab === 'versions' && (
              <div className="space-y-3">
                <div className="flex gap-2">
                  <input
                    value={versionLabel}
                    onChange={(e) => setVersionLabel(e.target.value)}
                    placeholder={t('federation_workspace.version_label', { defaultValue: 'Label (optional)' })}
                    className="min-w-0 flex-1 rounded border border-border px-2 py-1"
                  />
                  <Button size="sm" disabled={saveVersionM.isPending} onClick={() => saveVersionM.mutate()}>
                    {t('federation_workspace.save_version', { defaultValue: 'Save version' })}
                  </Button>
                </div>
                <ul className="space-y-2">
                  {(versionsQ.data ?? []).map((v) => (
                    <li key={v.id} className="flex items-center gap-2">
                      <span className="flex-1 truncate">
                        v{v.version_number} {v.label ?? ''}
                      </span>
                      <Button size="sm" variant="ghost" onClick={() => setSearch({ version: String(v.version_number) })}>
                        {t('federation_workspace.view', { defaultValue: 'View' })}
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => restoreM.mutate(v.version_number)}>
                        {t('federation_workspace.restore', { defaultValue: 'Restore' })}
                      </Button>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {tab === 'issues' && (
              <div className="space-y-3">
                <div className="flex gap-2">
                  <input
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                    placeholder={t('federation_workspace.issue_title', { defaultValue: 'Issue title' })}
                    className="min-w-0 flex-1 rounded border border-border px-2 py-1"
                  />
                  <Button size="sm" disabled={!title.trim() || !scene || raiseM.isPending} onClick={() => raiseM.mutate()}>
                    {t('federation_workspace.raise_issue', { defaultValue: 'Raise issue' })}
                  </Button>
                </div>
                <p className="text-xs text-content-tertiary">
                  {t('federation_workspace.issue_hint', {
                    defaultValue: 'The issue records the current view and the model versions loaded.',
                  })}
                </p>
                <ul className="space-y-2">
                  {topics.map((tp) => {
                    const ctx = tp.federation_context as FederationContext | null | undefined;
                    return (
                      <li key={tp.guid}>
                        <button
                          type="button"
                          onClick={() => void openIssue(tp.guid)}
                          className={`w-full text-left ${openTopic === tp.guid ? 'font-semibold' : ''}`}
                        >
                          {tp.title}
                        </button>
                        <div className="text-xs text-content-tertiary">{describeContext(ctx)}</div>
                        <a
                          className="text-xs text-oe-blue"
                          href={buildWorkspaceLink(federationId, { topic: tp.guid })}
                        >
                          {t('federation_workspace.copy_link', { defaultValue: 'Link' })}
                        </a>
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}

            {tab === 'clashes' && (
              <div className="space-y-3">
                <Button size="sm" disabled={clashM.isPending} onClick={() => clashM.mutate()}>
                  {t('federation_workspace.run_clash', { defaultValue: 'Run clash detection' })}
                </Button>
                <select
                  value={runId ?? ''}
                  onChange={(e) => setRunId(e.target.value || null)}
                  className="w-full rounded border border-border px-2 py-1"
                  aria-label={t('federation_workspace.clash_run', { defaultValue: 'Clash run' })}
                >
                  <option value="">{t('federation_workspace.select_run', { defaultValue: 'Select a run' })}</option>
                  {(runsQ.data ?? []).map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name} ({r.total_clashes})
                    </option>
                  ))}
                </select>
                <ul className="space-y-1">
                  {(resultsQ.data?.items ?? []).map((r) => (
                    <li key={r.id}>
                      <button
                        type="button"
                        onClick={() => focusClash(r)}
                        className={`w-full truncate text-left ${resultId === r.id ? 'font-semibold' : ''}`}
                      >
                        {r.a_name} / {r.b_name}
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}

export default FederationWorkspacePage;
