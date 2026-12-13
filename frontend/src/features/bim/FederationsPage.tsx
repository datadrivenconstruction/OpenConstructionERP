// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * BIM Federations — Slice 1.
 *
 * Lists/manages groups of N BIM models that share an origin (e.g.
 * architectural + structural + MEP). Slice 1 is data + list/detail UI
 * only; the federated 3D viewer that composes the members into a
 * single scene is deferred to Slice 2.
 *
 * Route: /bim/federations
 *
 * Endpoints (mounted at /api/v1/bim-hub/federations/ — note that the
 * module mounts under `bim-hub`/`bim_hub`, not the unqualified `/bim/`
 * prefix mentioned in early specs):
 *   GET    /federations/?project_id=...           — list
 *   POST   /federations/                          — create
 *   GET    /federations/{id}                      — detail with members
 *   PUT    /federations/{id}                      — update meta
 *   DELETE /federations/{id}                      — delete (cascade)
 *   POST   /federations/{id}/models               — add member
 *   DELETE /federations/{id}/models/{model_id}    — remove member
 */

import { Fragment, useState, useMemo, useCallback, useEffect, Suspense, type ReactNode } from 'react';
import { heavyLazy } from '@/shared/ui/DemoHeavyGate';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery, useQueries, useQueryClient } from '@tanstack/react-query';
import { Network, Layers, Activity, Boxes, ScanSearch, ArrowRight } from 'lucide-react';

import { apiGet, apiPost, apiPut, apiDelete } from '@/shared/lib/api';
import { fetchProjectList } from '@/shared/lib/projectList';
import {
  Badge,
  Breadcrumb,
  Button,
  Card,
  CardContent,
  CardHeader,
  CollapsibleSection,
  ConfirmDialog,
  DismissibleInfo,
  IntroRichText,
  EmptyState,
  Input,
  WideModal,
  WideModalSection,
  WideModalField,
} from '@/shared/ui';
import { PageHeader } from '@/shared/ui/PageHeader';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { useToastStore } from '@/stores/useToastStore';
import { useTabKeyboardNav } from '@/shared/hooks/useTabKeyboardNav';
import { useAuthStore } from '@/stores/useAuthStore';
import { usePermissionReason } from '@/shared/lib/permissionReason';
import { useHasPermission } from '@/shared/lib/permissionGates';
import { useProjectContextStore } from '@/stores/useProjectContextStore';

import { FederationTypeTree } from './FederationTypeTree';
import { federationWorkspaceApi } from './federationWorkspaceApi';
import { buildWorkspaceLink } from './federationWorkspace';
import {
  diffHasChanges,
  diffSummaryCounts,
  formatDrift,
  hasActionableIssues,
  issueBreakdown,
  parseSnapshotPayload,
  readinessPercent,
  snapshotFileName,
  snapshotMatchesFederation,
  stateLabelKey,
  toneForState,
  type FederationDiff,
  type FederationHealth,
  type FederationMemberHealthState,
  type FederationSnapshot,
  type HealthTone,
} from './federationHealth';
import { getNumberLocale } from '@/stores/usePreferencesStore';

// The federated 3D viewer pulls in Three.js, so it is code-split and only
// fetched when a user actually opens the "3D" tab of a federation.
const FederatedViewer = heavyLazy(() => import('./FederatedViewer'), { compact: true });

/* ── Types ─────────────────────────────────────────────────────────── */

type FederationDiscipline =
  | 'arch'
  | 'struct'
  | 'mep'
  | 'landscape'
  | 'civil'
  | 'other';

interface OriginOffset {
  x: number;
  y: number;
  z: number;
}

interface FederationMember {
  id: string;
  federation_id: string;
  bim_model_id: string;
  discipline: FederationDiscipline | string;
  color_hint: string | null;
  visible: boolean;
  z_order: number;
  created_at: string;
  updated_at: string;
}

interface FederationSummary {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  origin_offset: Partial<OriginOffset>;
  shared_units: string;
  member_count: number;
  created_at: string;
  updated_at: string;
}

interface FederationDetail extends FederationSummary {
  members: FederationMember[];
}

interface FederationListPayload {
  items: FederationSummary[];
  total: number;
}

interface ProjectLite {
  id: string;
  name: string;
}

interface BimModelLite {
  id: string;
  name: string;
  discipline: string | null;
}

interface BimModelsPayload {
  items: BimModelLite[];
  total: number;
}

const DISCIPLINE_PALETTE: Record<FederationDiscipline, string> = {
  arch: '#8b5cf6',
  struct: '#f97316',
  mep: '#0ea5e9',
  landscape: '#10b981',
  civil: '#737373',
  other: '#94a3b8',
};

const DISCIPLINE_ORDER: FederationDiscipline[] = [
  'arch',
  'struct',
  'mep',
  'landscape',
  'civil',
  'other',
];

/* ── API helpers ────────────────────────────────────────────────────── */

const BASE = '/v1/bim-hub/federations';

async function fetchProjects(): Promise<ProjectLite[]> {
  return fetchProjectList<ProjectLite[]>();
}

async function fetchFederations(projectId: string): Promise<FederationListPayload> {
  return apiGet<FederationListPayload>(
    `${BASE}/?project_id=${encodeURIComponent(projectId)}`,
  );
}

async function fetchFederation(id: string): Promise<FederationDetail> {
  return apiGet<FederationDetail>(`${BASE}/${id}`);
}

async function fetchProjectBimModels(projectId: string): Promise<BimModelsPayload> {
  return apiGet<BimModelsPayload>(
    `/v1/bim-hub/?project_id=${encodeURIComponent(projectId)}`,
  );
}

interface CreateBody {
  project_id: string;
  name: string;
  description?: string;
  origin_offset?: OriginOffset;
  shared_units?: string;
}

async function createFederation(body: CreateBody): Promise<FederationSummary> {
  return apiPost<FederationSummary, CreateBody>(`${BASE}/`, body);
}

async function updateFederation(
  id: string,
  body: { name: string; description: string | null; shared_units: string },
): Promise<FederationDetail> {
  return apiPut<FederationDetail, typeof body>(`${BASE}/${id}`, body);
}

async function deleteFederation(id: string): Promise<void> {
  await apiDelete(`${BASE}/${id}`);
}

interface AddMemberBody {
  bim_model_id: string;
  discipline: FederationDiscipline;
  color_hint?: string | null;
  visible: boolean;
  z_order: number;
}

async function addMember(
  fedId: string,
  body: AddMemberBody,
): Promise<FederationMember> {
  return apiPost<FederationMember, AddMemberBody>(
    `${BASE}/${fedId}/models`,
    body,
  );
}

async function removeMember(fedId: string, modelId: string): Promise<void> {
  await apiDelete(`${BASE}/${fedId}/models/${modelId}`);
}

async function fetchFederationHealth(id: string): Promise<FederationHealth> {
  return apiGet<FederationHealth>(`${BASE}/${id}/health`);
}

async function fetchFederationSnapshot(id: string): Promise<FederationSnapshot> {
  return apiGet<FederationSnapshot>(`${BASE}/${id}/snapshot`);
}

async function postFederationDiff(
  id: string,
  oldSnapshot: FederationSnapshot,
): Promise<FederationDiff> {
  return apiPost<FederationDiff, FederationSnapshot>(
    `${BASE}/${id}/diff`,
    oldSnapshot,
  );
}

/* ── Health tone → Tailwind classes ────────────────────────────────── */

const HEALTH_TONE_CLASSES: Record<HealthTone, string> = {
  green: 'bg-semantic-success-bg text-semantic-success border-semantic-success/30',
  amber: 'bg-semantic-warning-bg text-semantic-warning border-semantic-warning/30',
  red: 'bg-semantic-error-bg text-semantic-error border-semantic-error/30',
  neutral: 'bg-surface-secondary text-content-secondary border-border',
};

/* ── New-federation modal ──────────────────────────────────────────── */

interface NewFederationModalProps {
  open: boolean;
  projectId: string;
  onClose: () => void;
  onCreated: (fed: FederationSummary) => void;
}

function NewFederationModal({
  open,
  projectId,
  onClose,
  onCreated,
}: NewFederationModalProps) {
  const { t } = useTranslation();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [sharedUnits, setSharedUnits] = useState('m');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const close = useCallback(() => {
    if (submitting) return;
    setName('');
    setDescription('');
    setSharedUnits('m');
    setError(null);
    onClose();
  }, [onClose, submitting]);

  const submit = useCallback(async () => {
    if (!name.trim()) {
      setError(t('bim.federation.error_name_required'));
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const created = await createFederation({
        project_id: projectId,
        name: name.trim(),
        description: description.trim() || undefined,
        shared_units: sharedUnits.trim() || 'm',
      });
      onCreated(created);
      close();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  }, [name, description, sharedUnits, projectId, onCreated, close, t]);

  return (
    <WideModal
      open={open}
      onClose={close}
      title={t('bim.federation.new_title')}
      subtitle={t('bim.federation.new_subtitle')}
      busy={submitting}
      size="md"
      footer={
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={close} disabled={submitting}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button onClick={submit} disabled={submitting}>
            {submitting
              ? t('bim.federation.creating')
              : t('bim.federation.create')}
          </Button>
        </div>
      }
    >
      <WideModalSection>
        <WideModalField label={t('bim.federation.field_name')}>
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={t('bim.federation.placeholder_name')}
          />
        </WideModalField>
        <WideModalField label={t('bim.federation.field_description')}>
          <Input
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder={t('bim.federation.placeholder_description')}
          />
        </WideModalField>
        <WideModalField label={t('bim.federation.field_shared_units')}>
          <Input
            value={sharedUnits}
            onChange={(e) => setSharedUnits(e.target.value)}
            placeholder="m"
          />
        </WideModalField>
        {error ? (
          <p className="mt-2 text-sm text-semantic-error" role="alert">
            {error}
          </p>
        ) : null}
      </WideModalSection>
    </WideModal>
  );
}

/* ── Health panel ──────────────────────────────────────────────────── */

function HealthStateBadge({
  state,
}: {
  state: FederationMemberHealthState | 'no_members';
}) {
  const { t } = useTranslation();
  const tone = toneForState(state);
  const label = t(`bim.federation.health.${stateLabelKey(state)}`, {
    defaultValue: state.replace(/_/g, ' '),
  });
  return (
    <span
      className={
        'inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium ' +
        HEALTH_TONE_CLASSES[tone]
      }
      data-testid={`federation-health-badge-${state}`}
    >
      {label}
    </span>
  );
}

interface FederationHealthPanelProps {
  federationId: string;
}

function FederationHealthPanel({ federationId }: FederationHealthPanelProps) {
  const { t } = useTranslation();
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['bim-federation-health', federationId],
    queryFn: () => fetchFederationHealth(federationId),
    enabled: !!federationId,
  });

  if (isLoading) {
    return (
      <p
        data-testid="federation-health-loading"
        className="p-2 text-sm text-content-tertiary"
      >
        {t('bim.federation.health.loading', {
          defaultValue: 'Checking member health…',
        })}
      </p>
    );
  }

  if (isError || !data) {
    return (
      <div
        data-testid="federation-health-error"
        role="alert"
        className="rounded border border-semantic-error/30 bg-semantic-error-bg p-3 text-sm text-semantic-error"
      >
        <div>
          {t('bim.federation.health.error', {
            defaultValue: 'Could not load federation health',
          })}
        </div>
        <Button variant="ghost" size="sm" onClick={() => void refetch()}>
          {t('common.retry', { defaultValue: 'Retry' })}
        </Button>
      </div>
    );
  }

  if (data.member_count === 0) {
    return (
      <div
        data-testid="federation-health-empty"
        className="rounded border border-dashed border-border bg-surface-secondary p-4 text-sm text-content-tertiary"
      >
        {t('bim.federation.health.no_members', {
          defaultValue:
            'Add member models to see a readiness report for this federation.',
        })}
      </div>
    );
  }

  const issues = issueBreakdown(data);
  const pct = readinessPercent(data.score);

  return (
    <div data-testid="federation-health-panel" className="space-y-4">
      {/* Headline readiness */}
      <div className="flex items-center justify-between rounded-lg border border-border bg-surface-elevated px-4 py-3">
        <div className="flex items-center gap-3">
          <HealthStateBadge state={data.overall_state} />
          <div>
            <div className="text-sm font-semibold text-content-primary">
              {t('bim.federation.health.readiness', {
                defaultValue: '{{pct}}% ready',
              }).replace('{{pct}}', String(pct))}
            </div>
            <div className="text-xs text-content-tertiary">
              {t('bim.federation.health.ready_of_total', {
                defaultValue: '{{ready}} of {{total}} members ready',
              })
                .replace('{{ready}}', String(data.ready_count))
                .replace('{{total}}', String(data.member_count))}
            </div>
          </div>
        </div>
        <div className="text-right">
          <div className="text-sm font-semibold text-content-primary">
            {data.total_elements.toLocaleString(getNumberLocale())}
          </div>
          <div className="text-xs text-content-tertiary">
            {t('bim.federation.health.total_elements', {
              defaultValue: 'elements',
            })}
          </div>
        </div>
      </div>

      {/* Readiness bar */}
      <div
        className="h-2 w-full overflow-hidden rounded-full bg-surface-secondary"
        role="progressbar"
        aria-valuenow={pct}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className="h-full rounded-full bg-semantic-success transition-all"
          style={{ width: `${pct}%` }}
        />
      </div>

      {/* Actionable issues summary */}
      {hasActionableIssues(data) ? (
        <div
          data-testid="federation-health-issues"
          className="flex flex-wrap items-center gap-2 rounded border border-semantic-warning/30 bg-semantic-warning-bg px-3 py-2 text-xs text-semantic-warning"
        >
          <span className="font-medium">
            {t('bim.federation.health.needs_attention', {
              defaultValue: 'Needs attention:',
            })}
          </span>
          {issues.map((issue) => (
            <span key={issue.state} className="inline-flex items-center gap-1">
              <HealthStateBadge state={issue.state} />
              <span>×{issue.count}</span>
            </span>
          ))}
          {data.spread_days !== null && data.spread_days > 0 ? (
            <span className="ml-1">
              {t('bim.federation.health.spread', {
                defaultValue: 'Update spread: {{days}} days',
              }).replace('{{days}}', String(data.spread_days))}
            </span>
          ) : null}
        </div>
      ) : (
        <div
          data-testid="federation-health-all-ready"
          className="rounded border border-semantic-success/30 bg-semantic-success-bg px-3 py-2 text-xs text-semantic-success"
        >
          {t('bim.federation.health.all_ready', {
            defaultValue: 'All members are converted, populated, and in sync.',
          })}
        </div>
      )}

      {/* Per-member rows */}
      <ul className="divide-y divide-border-light rounded border border-border">
        {data.members.map((m) => (
          <li
            key={m.member_id}
            data-testid={`federation-health-member-${m.bim_model_id}`}
            className="flex items-center justify-between gap-3 px-3 py-2"
          >
            <div className="flex items-center gap-2">
              <Badge>
                {t(`bim.federation.disc_${m.discipline}`, {
                  defaultValue: m.discipline,
                })}
              </Badge>
              <span className="text-sm text-content-secondary">{m.model_name}</span>
              <span className="text-xs text-content-quaternary">
                {m.element_count.toLocaleString(getNumberLocale())}{' '}
                {t('bim.federation.health.elements_short', {
                  defaultValue: 'el.',
                })}
              </span>
            </div>
            <div className="flex items-center gap-2">
              {m.staleness_days !== null && m.staleness_days > 0 ? (
                <span className="text-xs text-content-quaternary">
                  {t('bim.federation.health.days_behind', {
                    defaultValue: '{{days}}d behind',
                  }).replace('{{days}}', String(m.staleness_days))}
                </span>
              ) : null}
              <HealthStateBadge state={m.state} />
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

/* ── Snapshot & diff panel ─────────────────────────────────────────── */

interface FederationSnapshotPanelProps {
  federationId: string;
}

function FederationSnapshotPanel({ federationId }: FederationSnapshotPanelProps) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const [diff, setDiff] = useState<FederationDiff | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const translateCode = useCallback(
    (code: string): string => {
      if (code === 'invalid_json_shape') {
        return t('bim.federation.snapshot.err_invalid_shape', {
          defaultValue: 'That file is not a valid federation snapshot.',
        });
      }
      if (code === 'schema_version_unsupported') {
        return t('bim.federation.snapshot.err_version', {
          defaultValue: 'This snapshot was made by a newer version and cannot be read.',
        });
      }
      if (code === 'federation_mismatch') {
        return t('bim.federation.snapshot.err_mismatch', {
          defaultValue: 'That snapshot belongs to a different federation.',
        });
      }
      return code;
    },
    [t],
  );

  const handleDownload = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      const snapshot = await fetchFederationSnapshot(federationId);
      const blob = new Blob([JSON.stringify(snapshot, null, 2)], {
        type: 'application/json',
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = snapshotFileName(snapshot);
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      addToast({
        type: 'success',
        title: t('bim.federation.snapshot.downloaded', {
          defaultValue: 'Snapshot downloaded',
        }),
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [federationId, addToast, t]);

  const handleUpload = useCallback(
    async (file: File) => {
      setBusy(true);
      setError(null);
      setDiff(null);
      try {
        const text = await file.text();
        let parsed: unknown;
        try {
          parsed = JSON.parse(text);
        } catch {
          throw new Error('invalid_json_shape');
        }
        const snapshot = parseSnapshotPayload(parsed);
        if (!snapshotMatchesFederation(snapshot, federationId)) {
          throw new Error('federation_mismatch');
        }
        const result = await postFederationDiff(federationId, snapshot);
        setDiff(result);
      } catch (e) {
        setError(translateCode(e instanceof Error ? e.message : String(e)));
      } finally {
        setBusy(false);
      }
    },
    [federationId, translateCode],
  );

  const counts = diff ? diffSummaryCounts(diff) : null;

  return (
    <div data-testid="federation-snapshot-panel" className="space-y-4">
      <p className="text-xs text-content-tertiary">
        {t('bim.federation.snapshot.intro', {
          defaultValue:
            'Download a snapshot of the current composition, then upload an earlier one to see what changed between coordination rounds.',
        })}
      </p>

      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" onClick={handleDownload} disabled={busy}>
          {t('bim.federation.snapshot.download', {
            defaultValue: 'Download snapshot',
          })}
        </Button>
        <label className="inline-flex">
          <span
            className={
              'cursor-pointer rounded border border-border px-3 py-1.5 text-sm font-medium text-content-secondary hover:bg-surface-secondary ' +
              (busy ? 'pointer-events-none opacity-60' : '')
            }
          >
            {t('bim.federation.snapshot.compare', {
              defaultValue: 'Compare with file…',
            })}
            <input
              type="file"
              accept="application/json,.json"
              className="hidden"
              data-testid="federation-snapshot-upload"
              disabled={busy}
              onChange={(e) => {
                const file = e.target.files?.[0];
                // Reset so re-selecting the same file fires onChange again.
                e.target.value = '';
                if (file) void handleUpload(file);
              }}
            />
          </span>
        </label>
      </div>

      {error ? (
        <p className="text-sm text-semantic-error" role="alert">
          {error}
        </p>
      ) : null}

      {diff ? (
        <div data-testid="federation-diff-result" className="space-y-3">
          {!diffHasChanges(diff) ? (
            <div className="rounded border border-semantic-success/30 bg-semantic-success-bg px-3 py-2 text-sm text-semantic-success">
              {t('bim.federation.snapshot.no_changes', {
                defaultValue: 'No composition changes since that snapshot.',
              })}
            </div>
          ) : (
            <>
              <div className="flex flex-wrap gap-2 text-xs">
                <span className="rounded bg-semantic-success-bg px-2 py-0.5 text-semantic-success">
                  +{counts?.added}{' '}
                  {t('bim.federation.snapshot.added', { defaultValue: 'added' })}
                </span>
                <span className="rounded bg-semantic-error-bg px-2 py-0.5 text-semantic-error">
                  -{counts?.removed}{' '}
                  {t('bim.federation.snapshot.removed', {
                    defaultValue: 'removed',
                  })}
                </span>
                <span className="rounded bg-semantic-warning-bg px-2 py-0.5 text-semantic-warning">
                  ~{counts?.changed}{' '}
                  {t('bim.federation.snapshot.changed', {
                    defaultValue: 'changed',
                  })}
                </span>
                <span className="rounded bg-surface-secondary px-2 py-0.5 text-content-secondary">
                  {formatDrift(diff.total_element_drift)}{' '}
                  {t('bim.federation.snapshot.element_drift', {
                    defaultValue: 'element drift',
                  })}
                </span>
              </div>

              {diff.added.length > 0 ? (
                <div>
                  <h4 className="oe-overline mb-1 text-semantic-success">
                    {t('bim.federation.snapshot.added', { defaultValue: 'added' })}
                  </h4>
                  <ul className="space-y-1 text-sm text-content-secondary">
                    {diff.added.map((m) => (
                      <li key={m.bim_model_id} className="flex items-center gap-2">
                        <Badge>{m.discipline}</Badge>
                        <span>{m.model_name}</span>
                        <span className="text-xs text-content-quaternary">
                          {m.element_count.toLocaleString(getNumberLocale())}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}

              {diff.removed.length > 0 ? (
                <div>
                  <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-semantic-error">
                    {t('bim.federation.snapshot.removed', {
                      defaultValue: 'removed',
                    })}
                  </h4>
                  <ul className="space-y-1 text-sm text-content-secondary">
                    {diff.removed.map((m) => (
                      <li key={m.bim_model_id} className="flex items-center gap-2">
                        <Badge>{m.discipline}</Badge>
                        <span className="line-through opacity-70">
                          {m.model_name}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}

              {diff.changed.length > 0 ? (
                <div>
                  <h4 className="oe-overline mb-1 text-semantic-warning">
                    {t('bim.federation.snapshot.changed', {
                      defaultValue: 'changed',
                    })}
                  </h4>
                  <ul className="space-y-1 text-sm text-content-secondary">
                    {diff.changed.map((d) => (
                      <li
                        key={d.bim_model_id}
                        className="flex items-center justify-between gap-2"
                      >
                        <div className="flex items-center gap-2">
                          <Badge>{d.discipline}</Badge>
                          <span>{d.model_name}</span>
                        </div>
                        <span
                          className={
                            'font-mono text-xs ' +
                            (d.element_count_delta >= 0
                              ? 'text-semantic-success'
                              : 'text-semantic-error')
                          }
                        >
                          {formatDrift(d.element_count_delta)}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </>
          )}
        </div>
      ) : null}
    </div>
  );
}

/* ── Detail drawer ──────────────────────────────────────────────────── */

interface FederationDetailDrawerProps {
  federationId: string | null;
  onClose: () => void;
  onChanged: () => void;
}

/**
 * Probe whether a BIM model's geometry endpoint is reachable, using HEAD
 * so we don't download the full GLB just to grey-out an unavailable row.
 * Returns ``true`` when the endpoint responds 2xx, ``false`` on 4xx/5xx,
 * and ``undefined`` while the request is in flight (so the UI can show a
 * neutral row until we know).
 */
async function probeGeometryAvailable(modelId: string): Promise<boolean> {
  const token = useAuthStore.getState().accessToken;
  const headers: Record<string, string> = { 'X-DDC-Client': 'OE/1.0' };
  if (token) headers.Authorization = `Bearer ${token}`;
  try {
    const resp = await fetch(
      `/api/v1/bim-hub/models/${encodeURIComponent(modelId)}/geometry/`,
      { method: 'HEAD', headers },
    );
    return resp.ok;
  } catch {
    return false;
  }
}

function FederationDetailDrawer({
  federationId,
  onClose,
  onChanged,
}: FederationDetailDrawerProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const open = federationId !== null;
  const updateReason = usePermissionReason('bim.update');
  const canUpdate = useHasPermission('bim.update');

  const { data, isLoading, refetch } = useQuery({
    queryKey: ['bim-federation-detail', federationId],
    queryFn: () => fetchFederation(federationId as string),
    enabled: open,
  });

  const { data: modelsPayload } = useQuery({
    queryKey: ['bim-models', data?.project_id],
    queryFn: () => fetchProjectBimModels(data!.project_id),
    enabled: !!data?.project_id,
  });

  const [addingModelId, setAddingModelId] = useState<string>('');
  const [addingDiscipline, setAddingDiscipline] =
    useState<FederationDiscipline>('arch');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [editName, setEditName] = useState('');
  const [editDescription, setEditDescription] = useState('');
  const [editUnits, setEditUnits] = useState('m');
  const startEdit = useCallback(() => {
    if (!data) return;
    setEditName(data.name);
    setEditDescription(data.description ?? '');
    setEditUnits(data.shared_units);
    setError(null);
    setEditing(true);
  }, [data]);
  const handleSaveEdit = useCallback(async () => {
    if (!data) return;
    if (!editName.trim()) {
      setError(t('bim.federation.error_name_required'));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await updateFederation(data.id, {
        name: editName.trim(),
        description: editDescription.trim() || null,
        shared_units: editUnits.trim() || 'm',
      });
      setEditing(false);
      await refetch();
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [data, editName, editDescription, editUnits, refetch, onChanged, t]);
  // Which sub-tab is visible inside the drawer.
  // The "3D" tab no longer mounts a federated viewer (the embedded scene
  // had unreliable geometry resolution for some members and surfaced raw
  // 404s in a yellow toast). Instead it renders a clickable list of member
  // models that deep-link to the per-model viewer at /bim/:modelId, which
  // is the supported & working 3D surface.
  const [activeTab, setActiveTab] = useState<
    'members' | 'health' | 'types' | 'snapshot' | '3d'
  >('members');
  const onTabKeyDown = useTabKeyboardNav<
    'members' | 'health' | 'types' | 'snapshot' | '3d'
  >({
    ids: ['members', 'health', 'types', 'snapshot', '3d'] as const,
    activeId: activeTab,
    onChange: setActiveTab,
    orientation: 'horizontal',
  });
  // FederationTypeTree calls this when a class is picked. We no longer
  // own a 3D scene here, so the best we can do is switch to the 3D tab
  // (the per-model viewers there are independent of the federation
  // selection — class-level isolation is only available inside an open
  // /bim/:modelId page).
  const handleSelectClass = useCallback(
    (_ifcClass: string) => {
      setActiveTab('3d');
    },
    [],
  );

  const memberModelIds = useMemo(
    () => new Set((data?.members ?? []).map((m) => m.bim_model_id)),
    [data?.members],
  );

  const availableModels = useMemo(
    () =>
      (modelsPayload?.items ?? []).filter((m) => !memberModelIds.has(m.id)),
    [modelsPayload, memberModelIds],
  );

  // Per-member geometry availability probe (HEAD). Used by the "3D" tab
  // to grey out rows whose geometry endpoint 404s so the user doesn't
  // navigate to a broken viewer page. We only fire the probes when the
  // 3D tab is active to keep the cost off the members/types tabs.
  const memberIds = useMemo(
    () => (data?.members ?? []).map((m) => m.bim_model_id),
    [data?.members],
  );
  const geometryProbes = useQueries({
    queries: memberIds.map((modelId) => ({
      queryKey: ['federation-member-geometry-probe', modelId],
      queryFn: () => probeGeometryAvailable(modelId),
      enabled: activeTab === '3d' && !!modelId,
      retry: false,
      staleTime: 60 * 1000,
    })),
  });
  const geometryAvailability = useMemo(() => {
    const map: Record<string, boolean | undefined> = {};
    memberIds.forEach((id, i) => {
      const q = geometryProbes[i];
      map[id] = q?.data;
    });
    return map;
  }, [memberIds, geometryProbes]);

  // Resolve a friendly model name from the project's BIM models list so
  // the 3D tab can show "Arch — Block A.ifc" instead of an 8-char UUID
  // slice. Falls back to the slice when the model is not in the list yet
  // (e.g. the catalogue hasn't loaded).
  const modelNameById = useMemo(() => {
    const map = new Map<string, string>();
    for (const m of modelsPayload?.items ?? []) map.set(m.id, m.name);
    return map;
  }, [modelsPayload]);

  const handleAdd = useCallback(async () => {
    if (!data || !addingModelId) return;
    setBusy(true);
    setError(null);
    try {
      await addMember(data.id, {
        bim_model_id: addingModelId,
        discipline: addingDiscipline,
        color_hint: DISCIPLINE_PALETTE[addingDiscipline] ?? null,
        visible: true,
        z_order: data.members.length,
      });
      setAddingModelId('');
      await refetch();
      onChanged();
      void queryClient.invalidateQueries({
        queryKey: ['bim-federation-detail', data.id],
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [data, addingModelId, addingDiscipline, refetch, onChanged, queryClient]);

  const handleRemove = useCallback(
    async (modelId: string) => {
      if (!data) return;
      setBusy(true);
      setError(null);
      try {
        await removeMember(data.id, modelId);
        await refetch();
        onChanged();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        setBusy(false);
      }
    },
    [data, refetch, onChanged],
  );

  const handleToggleVisible = useCallback(
    async (member: FederationMember) => {
      if (!data) return;
      setBusy(true);
      setError(null);
      try {
        await federationWorkspaceApi.patchMember(data.id, member.bim_model_id, {
          visible: !member.visible,
        });
        await refetch();
        onChanged();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        setBusy(false);
      }
    },
    [data, refetch, onChanged],
  );

  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      className="fixed inset-y-0 right-0 z-drawer flex w-full max-w-2xl flex-col border-l border-border bg-surface-elevated shadow-xl"
    >
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-border px-4 py-4 sm:px-6">
        <div className="min-w-0 flex-1 basis-48">
          <h2 className="oe-section-title text-content-primary">
            {data?.name ?? t('bim.federation.loading')}
          </h2>
          {data?.description ? (
            <p className="mt-0.5 text-sm text-content-tertiary">{data.description}</p>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {/* CONN-28: seed a clash run from the federation's member models.
              Clash detection needs a federated (>1 model) scope, so the
              action is only offered once the federation has at least two
              members. The member ids ride the ``?models=`` deep-link that
              ClashDetectionPage pre-selects into the run config. */}
          {data && data.members.length >= 2 ? (
            <Button
              size="sm"
              data-testid="federation-run-clash"
              onClick={() => {
                const modelIds = data.members
                  .map((m) => m.bim_model_id)
                  .filter(Boolean);
                const qs = new URLSearchParams({
                  project: data.project_id,
                  models: modelIds.join(','),
                });
                navigate(`/clash?${qs.toString()}`);
              }}
            >
              {t('bim.federation.run_clash', {
                defaultValue: 'Run clash detection',
              })}
            </Button>
          ) : null}
          {data ? (
            <>
              <Button
                variant="ghost"
                size="sm"
                data-testid="federation-edit"
                onClick={startEdit}
                disabledReason={updateReason}
                disabled={busy || editing}
              >
                {t('bim.federation.edit', { defaultValue: 'Edit' })}
              </Button>
              <Button
                size="sm"
                variant="secondary"
                data-testid="federation-open-workspace"
                onClick={() => navigate(buildWorkspaceLink(data.id))}
              >
                {t('bim.federation.open_workspace', { defaultValue: 'Workspace' })}
              </Button>
            </>
          ) : null}
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-content-tertiary hover:bg-surface-secondary"
            aria-label={t('common.close', { defaultValue: 'Close' })}
          >
            ×
          </button>
        </div>
      </header>

      <div className="flex-1 overflow-y-auto px-4 py-4 sm:px-6">
        {isLoading ? (
          <p className="text-sm text-content-tertiary">
            {t('bim.federation.loading')}
          </p>
        ) : data ? (
          <>
            {editing ? (
              <div className="mb-4 space-y-2 rounded-lg border border-border p-3">
                <Input
                  aria-label={t('bim.federation.field_name')}
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                />
                <Input
                  aria-label={t('bim.federation.field_description')}
                  value={editDescription}
                  onChange={(e) => setEditDescription(e.target.value)}
                />
                <Input
                  aria-label={t('bim.federation.field_shared_units')}
                  value={editUnits}
                  onChange={(e) => setEditUnits(e.target.value)}
                />
                {error ? <p role="alert" className="text-sm text-semantic-error">{error}</p> : null}
                <div className="flex justify-end gap-2">
                  <Button variant="ghost" size="sm" onClick={() => setEditing(false)} disabled={busy}>
                    {t('common.cancel', { defaultValue: 'Cancel' })}
                  </Button>
                  <Button size="sm" data-testid="federation-edit-save" onClick={() => void handleSaveEdit()} disabled={busy}>
                    {t('common.save', { defaultValue: 'Save' })}
                  </Button>
                </div>
              </div>
            ) : null}
            <div className="mb-4 grid grid-cols-3 gap-3 text-sm">
              <div>
                <div className="text-xs uppercase tracking-wide text-content-quaternary">
                  {t('bim.federation.field_shared_units')}
                </div>
                <div className="text-content-secondary">{data.shared_units}</div>
              </div>
              <div>
                <div className="text-xs uppercase tracking-wide text-content-quaternary">
                  {t('bim.federation.member_count')}
                </div>
                <div className="text-content-secondary">{data.member_count}</div>
              </div>
              <div>
                <div className="text-xs uppercase tracking-wide text-content-quaternary">
                  {t('bim.federation.field_origin_offset')}
                </div>
                <div className="text-content-secondary">
                  {`${data.origin_offset.x ?? 0}, ${data.origin_offset.y ?? 0}, ${data.origin_offset.z ?? 0}`}
                </div>
              </div>
            </div>

            {/* 3-tab layout — Members / Element types / 3D. The 3D tab
                used to mount a federated viewer; it now renders a list of
                clickable member-model rows that deep-link to the per-model
                /bim/:modelId viewer (see the 3D panel below for details). */}
            <div
              role="tablist"
              aria-label={t('bim.federation.tabs_label', {
                defaultValue: 'Federation views',
              })}
              onKeyDown={onTabKeyDown}
              className="mb-3 flex items-center gap-1 border-b border-border"
            >
              {(
                [
                  ['members', t('bim.federation.tab_members', { defaultValue: 'Members' })],
                  ['health', t('bim.federation.tab_health', { defaultValue: 'Health' })],
                  ['types', t('bim.federation.tab_types', { defaultValue: 'Element types' })],
                  ['snapshot', t('bim.federation.tab_snapshot', { defaultValue: 'Snapshot & diff' })],
                  ['3d', t('bim.federation.tab_3d', { defaultValue: '3D' })],
                ] as Array<[typeof activeTab, string]>
              ).map(([key, label]) => {
                const isActive = activeTab === key;
                return (
                  <button
                    key={key}
                    type="button"
                    role="tab"
                    id={`federation-tab-${key}`}
                    aria-selected={isActive}
                    aria-controls={`federation-tab-panel-${key}`}
                    tabIndex={isActive ? 0 : -1}
                    data-testid={`federation-tab-${key}`}
                    onClick={() => setActiveTab(key)}
                    className={
                      'px-3 py-1.5 -mb-px border-b-2 text-sm font-medium transition-colors ' +
                      (isActive
                        ? 'border-oe-blue text-oe-blue'
                        : 'border-transparent text-content-tertiary hover:text-content-secondary')
                    }
                  >
                    {label}
                  </button>
                );
              })}
            </div>

            {activeTab === 'members' ? (
              <div data-testid="federation-tab-panel-members" role="tabpanel" id="federation-tab-panel-members" aria-labelledby="federation-tab-members">
                <h3 className="oe-card-title mb-2 text-content-secondary">
                  {t('bim.federation.members')}
                </h3>
                {data.members.length === 0 ? (
                  <p className="mb-4 text-sm text-content-tertiary">
                    {t('bim.federation.no_members')}
                  </p>
                ) : (
                  <ul className="mb-4 divide-y divide-border-light rounded border border-border">
                    {data.members.map((m) => (
                      <li
                        key={m.id}
                        className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-3 py-2"
                      >
                        <div className="flex min-w-0 flex-wrap items-center gap-3">
                          <span
                            className="inline-block h-4 w-4 rounded"
                            style={{
                              backgroundColor:
                                m.color_hint ||
                                DISCIPLINE_PALETTE[
                                  m.discipline as FederationDiscipline
                                ] ||
                                '#94a3b8',
                            }}
                            aria-hidden
                          />
                          <Badge>{t(`bim.federation.disc_${m.discipline}`, {
                            defaultValue: m.discipline,
                          })}</Badge>
                          <span className="text-sm text-content-secondary">
                            {modelNameById.get(m.bim_model_id) ??
                              m.bim_model_id.slice(0, 8)}
                          </span>
                          <span className="text-xs text-content-quaternary">
                            z={m.z_order}
                          </span>
                        </div>
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => void handleToggleVisible(m)}
                            disabled={busy || !canUpdate}
                            title={updateReason}
                            data-testid={`federation-toggle-visible-${m.bim_model_id}`}
                            className="text-xs text-content-tertiary hover:text-content-secondary"
                          >
                            {m.visible
                              ? t('bim.federation.visible')
                              : t('bim.federation.hidden')}
                          </button>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => handleRemove(m.bim_model_id)}
                            disabledReason={updateReason}
                            disabled={busy}
                          >
                            {t('bim.federation.remove')}
                          </Button>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}

                <h3 className="oe-card-title mb-2 text-content-secondary">
                  {t('bim.federation.add_member')}
                </h3>
                <div className="flex flex-wrap items-end gap-2">
                  <label className="flex flex-col text-xs text-content-tertiary">
                    {t('bim.federation.bim_model')}
                    <select
                      value={addingModelId}
                      onChange={(e) => setAddingModelId(e.target.value)}
                      className="oe-select-sm mt-1"
                    >
                      <option value="">
                        {t('bim.federation.select_model')}
                      </option>
                      {availableModels.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex flex-col text-xs text-content-tertiary">
                    {t('bim.federation.field_discipline')}
                    <select
                      value={addingDiscipline}
                      onChange={(e) =>
                        setAddingDiscipline(e.target.value as FederationDiscipline)
                      }
                      className="oe-select-sm mt-1"
                    >
                      {DISCIPLINE_ORDER.map((d) => (
                        <option key={d} value={d}>
                          {t(`bim.federation.disc_${d}`, { defaultValue: d })}
                        </option>
                      ))}
                    </select>
                  </label>
                  <Button
                    onClick={handleAdd}
                    disabledReason={updateReason}
                    disabled={busy || !addingModelId}
                    size="sm"
                  >
                    {t('bim.federation.add')}
                  </Button>
                </div>
                {error ? (
                  <p className="mt-2 text-sm text-semantic-error">{error}</p>
                ) : null}
              </div>
            ) : null}

            {activeTab === 'health' ? (
              <div
                data-testid="federation-tab-panel-health"
                role="tabpanel"
                id="federation-tab-panel-health"
                aria-labelledby="federation-tab-health"
              >
                <FederationHealthPanel federationId={data.id} />
              </div>
            ) : null}

            {activeTab === 'snapshot' ? (
              <div
                data-testid="federation-tab-panel-snapshot"
                role="tabpanel"
                id="federation-tab-panel-snapshot"
                aria-labelledby="federation-tab-snapshot"
              >
                <FederationSnapshotPanel federationId={data.id} />
              </div>
            ) : null}

            {activeTab === 'types' ? (
              <div data-testid="federation-tab-panel-types" role="tabpanel" id="federation-tab-panel-types" aria-labelledby="federation-tab-types">
                {/* Slice 2: federation-flat (NOT per-model) element-type
                    tree. Mirrors BIM coordination tools — IfcClass is the primary
                    axis so cross-model selections ("color all
                    IfcDuctSegment red") are a single click. */}
                <FederationTypeTree
                  federationId={data.id}
                  onSelectClass={handleSelectClass}
                />
              </div>
            ) : null}

            {activeTab === '3d' ? (
              <div
                data-testid="federation-tab-panel-3d"
                role="tabpanel"
                id="federation-tab-panel-3d"
                aria-labelledby="federation-tab-3d"
              >
                {/* Coordinated federated scene: every member composed on one
                    shared origin, colour-coded by discipline. The embedded
                    viewer fails soft (per-member "no geometry yet" notes and a
                    WebGL fallback) so one unconverted or non-GLB model never
                    blanks the whole canvas. A single model can still be opened
                    on its own, with element tools, from the list below. */}
                <h3 className="oe-card-title mb-1 text-content-secondary">
                  {t('bim.federation.coordinated_3d_title', {
                    defaultValue: 'Coordinated 3D model',
                  })}
                </h3>
                <p className="mb-3 text-xs text-content-tertiary">
                  {t('bim.federation.coordinated_3d_subtitle', {
                    defaultValue:
                      'Every model in this federation, loaded together on one shared origin. Use the controls in the scene to color by discipline, frame the model, and show or hide each file.',
                  })}
                </p>
                {data.members.length > 0 ? (
                  <Suspense
                    fallback={
                      <div
                        data-testid="federation-3d-viewer-loading"
                        className="flex h-[60vh] min-h-[400px] w-full items-center justify-center rounded-lg border border-border bg-surface-secondary text-sm text-content-tertiary"
                      >
                        {t('bim.federation.viewer.loading', {
                          defaultValue: 'Loading federation geometry…',
                        })}
                      </div>
                    }
                  >
                    <FederatedViewer federationId={data.id} />
                  </Suspense>
                ) : null}
                {data.members.length > 0 ? (
                  <h4 className="oe-card-title mb-2 mt-5 text-content-secondary">
                    {t('bim.federation.open_single_member_title', {
                      defaultValue: 'Open a single model with full tools',
                    })}
                  </h4>
                ) : null}
                {data.members.length === 0 ? (
                  <p className="text-sm text-content-tertiary">
                    {t('bim.federation.no_members')}
                  </p>
                ) : (
                  <ul
                    className="divide-y divide-border-light rounded border border-border"
                    data-testid="federation-tab-panel-3d-list"
                  >
                    {data.members.map((m) => {
                      const available = geometryAvailability[m.bim_model_id];
                      const isUnavailable = available === false;
                      const isProbing = available === undefined;
                      const friendlyName =
                        modelNameById.get(m.bim_model_id) ??
                        m.bim_model_id.slice(0, 8);
                      const baseRow =
                        'flex w-full items-center justify-between gap-3 px-3 py-2 text-left transition-colors';
                      const enabledRow =
                        baseRow +
                        ' hover:bg-surface-secondary focus:outline-none focus:ring-2 focus:ring-oe-blue/40';
                      const disabledRow =
                        baseRow + ' cursor-not-allowed opacity-60';
                      const swatchColor =
                        m.color_hint ||
                        DISCIPLINE_PALETTE[
                          m.discipline as FederationDiscipline
                        ] ||
                        '#94a3b8';
                      return (
                        <li key={m.id}>
                          {isUnavailable ? (
                            <div
                              className={disabledRow}
                              data-testid={`federation-3d-row-${m.bim_model_id}`}
                              aria-disabled="true"
                            >
                              <div className="flex items-center gap-3">
                                <span
                                  className="inline-block h-4 w-4 rounded"
                                  style={{ backgroundColor: swatchColor }}
                                  aria-hidden
                                />
                                <Badge>
                                  {t(`bim.federation.disc_${m.discipline}`, {
                                    defaultValue: m.discipline,
                                  })}
                                </Badge>
                                <span className="text-sm text-content-secondary">
                                  {friendlyName}
                                </span>
                              </div>
                              <span className="text-xs text-content-quaternary">
                                {t('bim.federation.geometry_unavailable', {
                                  defaultValue: 'Geometry not available',
                                })}
                              </span>
                            </div>
                          ) : (
                            <button
                              type="button"
                              className={enabledRow}
                              data-testid={`federation-3d-row-${m.bim_model_id}`}
                              onClick={() =>
                                navigate(`/bim/${m.bim_model_id}`)
                              }
                              aria-label={t(
                                'bim.federation.open_member_in_3d_aria',
                                {
                                  defaultValue: 'Open {{name}} in 3D viewer',
                                  name: friendlyName,
                                },
                              )}
                            >
                              <div className="flex items-center gap-3">
                                <span
                                  className="inline-block h-4 w-4 rounded"
                                  style={{ backgroundColor: swatchColor }}
                                  aria-hidden
                                />
                                <Badge>
                                  {t(`bim.federation.disc_${m.discipline}`, {
                                    defaultValue: m.discipline,
                                  })}
                                </Badge>
                                <span className="text-sm text-content-secondary">
                                  {friendlyName}
                                </span>
                              </div>
                              <span className="text-xs text-oe-blue">
                                {isProbing
                                  ? t('bim.federation.checking', {
                                      defaultValue: 'Checking…',
                                    })
                                  : t('bim.federation.openIn3D', {
                                      defaultValue: 'Open in 3D viewer →',
                                    })}
                              </span>
                            </button>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            ) : null}
          </>
        ) : null}
      </div>
    </div>
  );
}

/* ── How-it-works flow + module integrations ───────────────────────────── */

/** A compact inline link to a sibling module (keeps the flow copy readable). */
function ModLink({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link to={to} className="font-medium text-oe-blue-text hover:underline">
      {children}
    </Link>
  );
}

/**
 * One-glance explainer of what a BIM federation is and how it connects to the
 * rest of the platform: it aligns the discipline models that share an origin
 * into one coordinated set, so clash checking, takeoff and the BOQ all read the
 * same models. Every connected module is a link so the workflow is obvious.
 */
function HowFederationsWork() {
  const { t } = useTranslation();

  const steps: { icon: ReactNode; title: string; desc: string }[] = [
    {
      icon: <Layers size={14} className="text-oe-blue" />,
      title: t('bim_federations.flow_1_title', { defaultValue: 'Group models' }),
      desc: t('bim_federations.flow_1_desc', {
        defaultValue: 'Add the architectural, structural and MEP models that share one origin.',
      }),
    },
    {
      icon: <Activity size={14} className="text-oe-blue" />,
      title: t('bim_federations.flow_2_title', { defaultValue: 'Check readiness' }),
      desc: t('bim_federations.flow_2_desc', {
        defaultValue:
          'See which members are converted, populated and in sync before coordinating.',
      }),
    },
    {
      icon: <Boxes size={14} className="text-oe-blue" />,
      title: t('bim_federations.flow_3_title', { defaultValue: 'Coordinate in 3D' }),
      desc: t('bim_federations.flow_3_desc', {
        defaultValue: 'Open every member on one shared origin, colour-coded by discipline.',
      }),
    },
    {
      icon: <ScanSearch size={14} className="text-oe-blue" />,
      title: t('bim_federations.flow_4_title', { defaultValue: 'Run clash detection' }),
      desc: t('bim_federations.flow_4_desc', {
        defaultValue: 'Seed a clash run straight from the members to find interferences.',
      }),
    },
  ];

  return (
    <CollapsibleSection
      storageKey="bim_federations.how"
      icon={<Network size={16} className="text-oe-blue" />}
      title={t('bim_federations.flow_title', { defaultValue: 'How BIM federations fit together' })}
    >
      <p className="text-xs text-content-tertiary">
        {t('bim_federations.flow_intro', {
          defaultValue:
            'A federation aligns the discipline models that share an origin into one coordinated set, so clash checking, takeoff and the bill of quantities all read the same models. This page is where that set is assembled.',
        })}
      </p>

      <ol className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2 2xl:flex 2xl:flex-row 2xl:items-stretch">
        {steps.map((s, i) => (
          <Fragment key={s.title}>
            <li className="flex-1 rounded-lg border border-border-light bg-surface-secondary/40 p-3">
              <div className="flex items-center gap-2">
                <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-oe-blue-subtle text-2xs font-semibold text-oe-blue-text">
                  {i + 1}
                </span>
                <span className="flex items-center gap-1 text-xs font-semibold text-content-primary">
                  {s.icon}
                  {s.title}
                </span>
              </div>
              <p className="mt-1.5 text-2xs leading-relaxed text-content-tertiary">{s.desc}</p>
            </li>
            {i < steps.length - 1 && (
              <li
                aria-hidden="true"
                className="hidden shrink-0 items-center self-center text-content-quaternary 2xl:flex"
              >
                <ArrowRight size={16} />
              </li>
            )}
          </Fragment>
        ))}
      </ol>

      <div className="mt-3 flex flex-col gap-1.5 border-t border-border-light pt-3 text-2xs text-content-tertiary sm:flex-row sm:flex-wrap sm:items-center sm:gap-x-5 sm:gap-y-1">
        <span>
          <span className="font-medium text-content-secondary">
            {t('bim_federations.flow_connects', { defaultValue: 'Connects with:' })}
          </span>{' '}
          <ModLink to="/bim">
            {t('bim_federations.mod_bim', { defaultValue: 'BIM viewer' })}
          </ModLink>{' '}
          ·{' '}
          <ModLink to="/clash">
            {t('bim_federations.mod_clash', { defaultValue: 'Clash detection' })}
          </ModLink>{' '}
          ·{' '}
          <ModLink to="/quantities">
            {t('bim_federations.mod_quantities', { defaultValue: 'Quantity takeoff' })}
          </ModLink>{' '}
          ·{' '}
          <ModLink to="/match-elements">
            {t('bim_federations.mod_match', { defaultValue: 'Match elements' })}
          </ModLink>
        </span>
      </div>
    </CollapsibleSection>
  );
}

/* ── Page ───────────────────────────────────────────────────────────── */

export function FederationsPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const { confirm, ...confirmProps } = useConfirm();
  const activeProjectId = useProjectContextStore((s) => s.activeProjectId);
  const createReason = usePermissionReason('bim.create');
  const deleteReason = usePermissionReason('bim.delete');
  const [projectId, setProjectId] = useState<string>('');
  const [createOpen, setCreateOpen] = useState(false);
  const [selectedFedId, setSelectedFedId] = useState<string | null>(null);

  const { data: projects } = useQuery({
    queryKey: ['projects-lite-for-federations'],
    queryFn: fetchProjects,
  });

  // Project selection lives in the global top-bar selector. Follow the
  // active project; fall back to the first project only when nothing is
  // active yet. Runs in an effect so we never call setState during render.
  useEffect(() => {
    const next =
      activeProjectId || (Array.isArray(projects) && projects.length > 0 ? projects[0]!.id : '');
    if (next && next !== projectId) setProjectId(next);
  }, [activeProjectId, projects, projectId]);

  const { data: federations, isLoading, isError, refetch } = useQuery({
    queryKey: ['bim-federations', projectId],
    queryFn: () => fetchFederations(projectId),
    enabled: !!projectId,
  });

  const invalidate = useCallback(() => {
    void queryClient.invalidateQueries({
      queryKey: ['bim-federations', projectId],
    });
  }, [queryClient, projectId]);

  const handleDelete = useCallback(
    async (id: string) => {
      const confirmed = await confirm({
        title: t('bim.federation.confirm_delete_title', {
          defaultValue: 'Delete federation?',
        }),
        message: t('bim.federation.confirm_delete', {
          defaultValue:
            'Delete this federation? Members will not be deleted, only the grouping.',
        }),
        confirmLabel: t('common.delete', { defaultValue: 'Delete' }),
        variant: 'danger',
      });
      if (!confirmed) return;
      try {
        await deleteFederation(id);
        void refetch();
        if (selectedFedId === id) setSelectedFedId(null);
      } catch (e) {
        addToast({
          type: 'error',
          title: t('bim.federation.delete_failed', {
            defaultValue: 'Could not delete federation',
          }),
          message: e instanceof Error ? e.message : String(e),
        });
      }
    },
    [addToast, confirm, refetch, selectedFedId, t],
  );

  const selectedProject = (projects ?? []).find((p) => p.id === projectId);

  return (
    <div className="space-y-5 animate-fade-in">
      <Breadcrumb
        items={[
          ...(selectedProject
            ? [{ label: selectedProject.name, to: `/projects/${selectedProject.id}` }]
            : []),
          { label: t('nav.bim_federations', { defaultValue: 'BIM Federations' }) },
        ]}
      />
      <PageHeader
        srTitle={t('nav.bim_federations', { defaultValue: 'BIM Federations' })}
        subtitle={t('bim.federation.page_subtitle')}
        actions={
          <Button
            onClick={() => setCreateOpen(true)}
            disabledReason={createReason}
            disabled={!projectId}
          >
            {t('bim.federation.new')}
          </Button>
        }
      />

      <DismissibleInfo
        storageKey="bim-federations"
        title={t('bim_federations.intro_title', {
          defaultValue: 'One coordinated model across every discipline',
        })}
        more={
          t('bim_federations.intro_more', { defaultValue: '' })
            ? <IntroRichText text={t('bim_federations.intro_more')} />
            : undefined
        }
        links={[
          { label: t('bim_federations.intro_link_bim', { defaultValue: 'BIM viewer' }), onClick: () => navigate('/bim') },
          { label: t('bim_federations.intro_link_clash', { defaultValue: 'Clash detection' }), onClick: () => navigate('/clash') },
        ]}
      >
        {t('bim_federations.intro_body', {
          defaultValue:
            'Group related models that share an origin, such as architectural, structural and MEP, into one federation. Manage the members of a set and open each model in the 3D viewer, so the disciplines stay aligned for clash checking, takeoff and BOQ work.',
        })}
      </DismissibleInfo>

      <HowFederationsWork />

      <section className="min-h-[60vh]">
        {!projectId ? (
          <EmptyState
            title={t('bim.no_project')}
            description={t('bim.no_project_desc')}
          />
        ) : isLoading ? (
          <p className="px-2 py-6 text-sm text-content-tertiary">
            {t('bim.federation.loading')}
          </p>
        ) : isError ? (
          <div role="alert" className="flex flex-col items-center gap-3 px-2 py-10 text-sm text-semantic-error">
            <p>{t('bim.federation.load_failed', { defaultValue: 'Could not load federations' })}</p>
            <Button variant="ghost" size="sm" onClick={() => void refetch()}>
              {t('common.retry', { defaultValue: 'Retry' })}
            </Button>
          </div>
        ) : !federations || federations.total === 0 ? (
          <EmptyState
            title={t('bim.federation.empty_title')}
            description={t('bim.federation.empty_desc')}
          />
        ) : (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {federations.items.map((f) => (
              <Card key={f.id} className="hover:shadow-md transition-shadow">
                <CardHeader
                  title={f.name}
                  subtitle={
                    f.description ?? t('bim.federation.no_description')
                  }
                />
                <CardContent>
                  <div className="flex items-center justify-between text-sm">
                    <Badge>
                      {t('bim.federation.member_count_n', {
                        count: f.member_count,
                        defaultValue: `${f.member_count} models`,
                      })}
                    </Badge>
                    <span className="text-xs text-content-quaternary">
                      {f.shared_units}
                    </span>
                  </div>
                  <div className="mt-3 flex justify-end gap-2">
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => setSelectedFedId(f.id)}
                    >
                      {t('bim.federation.open')}
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => handleDelete(f.id)}
                      disabledReason={deleteReason}
                    >
                      {t('bim.federation.delete')}
                    </Button>
                  </div>
                </CardContent>
              </Card>
            ))}
          </div>
        )}
      </section>

      <NewFederationModal
        open={createOpen}
        projectId={projectId}
        onClose={() => setCreateOpen(false)}
        onCreated={() => {
          setCreateOpen(false);
          invalidate();
          void refetch();
        }}
      />

      <FederationDetailDrawer
        federationId={selectedFedId}
        onClose={() => setSelectedFedId(null)}
        onChanged={invalidate}
      />

      <ConfirmDialog {...confirmProps} />
    </div>
  );
}

