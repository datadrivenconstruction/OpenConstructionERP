// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Opening / penetration requests: the register of every request, the
 * approved-openings register grouped by level and host, and a detail drawer
 * with the 3D host preview, the sheet pin, the workflow and the history.
 */

import { useMemo, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { fmtFixed } from '@/shared/lib/formatters';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Clock, FileDown, FolderUp, Gauge, Plus, Share2, SquareDashed } from 'lucide-react';
import {
  Badge,
  Breadcrumb,
  Button,
  Card,
  EmptyState,
  KpiBand,
  MiniGeometryPreview,
  SideDrawer,
  Skeleton,
} from '@/shared/ui';
import { PageHeader } from '@/shared/ui/PageHeader';
import { IssueHubLink } from '@/features/issues/IssueHubLink';
import { getErrorMessage } from '@/shared/lib/api';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useToastStore } from '@/stores/useToastStore';
import {
  OPENING_STATUSES,
  PENETRATING_SYSTEMS,
  groupRegister,
  isOverdueOpening,
  openingsApi,
  sizeLabel,
  statusTone,
  type Opening,
  type OpeningStatus,
  type PenetratingSystem,
} from './api';

type Tab = 'requests' | 'register';

const inputCls = 'oe-input w-full';

function StatusBadge({ status }: { status: OpeningStatus }) {
  const { t } = useTranslation();
  return (
    <Badge variant={statusTone(status)} size="sm">
      {t(`openings.status.${status}`, { defaultValue: status.replace(/_/g, ' ') })}
    </Badge>
  );
}

/** Where the opening sits on its sheet: a pin on a page-shaped frame. */
export function SheetPin({ opening }: { opening: Opening }) {
  const { t } = useTranslation();
  if (!opening.document_id) return null;
  const x = opening.sheet_x ?? null;
  const y = opening.sheet_y ?? null;
  return (
    <div className="space-y-1" data-testid="opening-sheet-pin">
      <div className="relative aspect-[1.414] w-full rounded border border-border-light bg-surface-secondary">
        {x != null && y != null && (
          <span
            className="absolute h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full bg-semantic-error ring-2 ring-white"
            style={{ left: `${x * 100}%`, top: `${y * 100}%` }}
          />
        )}
      </div>
      <Link className="text-xs text-oe-blue hover:underline" to={`/documents?id=${encodeURIComponent(opening.document_id)}`}>
        {t('openings.detail.open_sheet', { defaultValue: 'Open sheet, page {{page}}', page: opening.page ?? 1 })}
      </Link>
    </div>
  );
}

function NewOpeningForm({ projectId, onDone }: { projectId: string; onDone: (o: Opening) => void }) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const [title, setTitle] = useState('');
  const [requesting, setRequesting] = useState('mechanical');
  const [host, setHost] = useState('structural');
  const [system, setSystem] = useState<PenetratingSystem>('duct');
  const [shape, setShape] = useState<'rect' | 'round'>('rect');
  const [w, setW] = useState('');
  const [h, setH] = useState('');
  const [d, setD] = useState('');
  const [level, setLevel] = useState('');
  const [fire, setFire] = useState('');
  const create = useMutation({
    mutationFn: () =>
      openingsApi.create(projectId, {
        title: title.trim(),
        requesting_discipline: requesting,
        host_discipline: host,
        penetrating_system: system,
        shape,
        width_mm: shape === 'rect' && w ? w : null,
        height_mm: shape === 'rect' && h ? h : null,
        diameter_mm: shape === 'round' && d ? d : null,
        level: level || null,
        fire_rating_required: fire || null,
      }),
    onSuccess: onDone,
    onError: (e) => addToast({ type: 'error', title: getErrorMessage(e) }),
  });
  const field = (label: string, node: ReactNode) => (
    <label className="block space-y-1 text-sm">
      <span className="text-content-secondary">{label}</span>
      {node}
    </label>
  );
  return (
    <form
      className="space-y-3"
      data-testid="opening-new-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (title.trim()) create.mutate();
      }}
    >
      {field(t('openings.field.title', { defaultValue: 'Title' }), <input className={inputCls} value={title} onChange={(e) => setTitle(e.target.value)} required />)}
      <div className="grid grid-cols-2 gap-3">
        {field(t('openings.field.requesting', { defaultValue: 'Requesting discipline' }), <input className={inputCls} value={requesting} onChange={(e) => setRequesting(e.target.value)} />)}
        {field(t('openings.field.host', { defaultValue: 'Host discipline' }), <input className={inputCls} value={host} onChange={(e) => setHost(e.target.value)} />)}
        {field(
          t('openings.field.system', { defaultValue: 'Penetrating system' }),
          <select className="oe-select w-full" value={system} onChange={(e) => setSystem(e.target.value as PenetratingSystem)}>
            {PENETRATING_SYSTEMS.map((s) => (
              <option key={s} value={s}>
                {t(`openings.system.${s}`, { defaultValue: s })}
              </option>
            ))}
          </select>,
        )}
        {field(
          t('openings.field.shape', { defaultValue: 'Shape' }),
          <select className="oe-select w-full" value={shape} onChange={(e) => setShape(e.target.value as 'rect' | 'round')}>
            <option value="rect">{t('openings.shape.rect', { defaultValue: 'Rectangular' })}</option>
            <option value="round">{t('openings.shape.round', { defaultValue: 'Round' })}</option>
          </select>,
        )}
        {shape === 'rect' ? (
          <>
            {field(t('openings.field.width', { defaultValue: 'Width (mm)' }), <input className={inputCls} inputMode="decimal" value={w} onChange={(e) => setW(e.target.value)} />)}
            {field(t('openings.field.height', { defaultValue: 'Height (mm)' }), <input className={inputCls} inputMode="decimal" value={h} onChange={(e) => setH(e.target.value)} />)}
          </>
        ) : (
          field(t('openings.field.diameter', { defaultValue: 'Diameter (mm)' }), <input className={inputCls} inputMode="decimal" value={d} onChange={(e) => setD(e.target.value)} />)
        )}
        {field(t('openings.field.level', { defaultValue: 'Level' }), <input className={inputCls} value={level} onChange={(e) => setLevel(e.target.value)} />)}
        {field(t('openings.field.fire_rating', { defaultValue: 'Fire rating required' }), <input className={inputCls} value={fire} onChange={(e) => setFire(e.target.value)} placeholder="EI 90" />)}
      </div>
      <Button type="submit" variant="primary" loading={create.isPending} disabled={!title.trim()}>
        {t('openings.action.create', { defaultValue: 'Create request' })}
      </Button>
    </form>
  );
}

function OpeningDetail({ opening, onChanged }: { opening: Opening; onChanged: () => void }) {
  const { t, i18n } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const [note, setNote] = useState('');
  const fail = (e: unknown) => addToast({ type: 'error', title: getErrorMessage(e) });
  const move = useMutation({
    mutationFn: (to: OpeningStatus) => openingsApi.transition(opening.id, to, note),
    onSuccess: () => {
      setNote('');
      onChanged();
    },
    onError: fail,
  });
  const handoff = useMutation({
    mutationFn: (target: 'inspection' | 'punch') => openingsApi.handoff(opening.id, target),
    onSuccess: onChanged,
    onError: fail,
  });
  const elementIds = [opening.host_stable_id, opening.penetrating_stable_id].filter((v): v is string => !!v);
  const row = (label: string, value: ReactNode) => (
    <>
      <dt className="text-content-secondary">{label}</dt>
      <dd>{value ?? '-'}</dd>
    </>
  );
  const fire = opening.fire_rating_required || opening.host_fire_rating;
  return (
    <div className="space-y-4 text-sm" data-testid="opening-drawer">
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge status={opening.status} />
        {isOverdueOpening(opening) && <Badge variant="error" size="sm">{t('openings.overdue', { defaultValue: 'Overdue' })}</Badge>}
        {opening.clash_resolved_at && (
          <Badge variant="neutral" size="sm">{t('openings.clash_gone', { defaultValue: 'Clash no longer found' })}</Badge>
        )}
      </div>

      {opening.host_model_id && elementIds.length > 0 && (
        <MiniGeometryPreview modelId={opening.host_model_id} elementIds={elementIds} width={420} height={220} />
      )}
      <SheetPin opening={opening} />

      <dl className="grid grid-cols-2 gap-x-4 gap-y-2">
        {row(t('openings.field.requesting', { defaultValue: 'Requesting discipline' }), opening.requesting_discipline)}
        {row(t('openings.field.host', { defaultValue: 'Host discipline' }), opening.host_discipline)}
        {row(t('openings.field.host_element', { defaultValue: 'Host element' }), opening.host_element_name || opening.host_stable_id)}
        {row(t('openings.field.system', { defaultValue: 'Penetrating system' }), t(`openings.system.${opening.penetrating_system}`, { defaultValue: opening.penetrating_system }))}
        {row(t('openings.field.size', { defaultValue: 'Size' }), <bdi dir="ltr">{sizeLabel(opening)}</bdi>)}
        {row(t('openings.field.level', { defaultValue: 'Level' }), opening.level)}
        {row(t('openings.field.fire_rating', { defaultValue: 'Fire rating required' }), fire)}
        {row(t('openings.field.seal', { defaultValue: 'Seal system' }), opening.seal_system)}
        {row(
          t('openings.field.sleeve_firestop', { defaultValue: 'Sleeve / firestop' }),
          `${opening.sleeve_required ? t('common.yes', { defaultValue: 'Yes' }) : t('common.no', { defaultValue: 'No' })} / ${
            opening.firestop_required ? t('common.yes', { defaultValue: 'Yes' }) : t('common.no', { defaultValue: 'No' })
          }`,
        )}
        {row(t('openings.field.due', { defaultValue: 'Decision due' }), opening.due_date)}
        {row(t('openings.field.revision', { defaultValue: 'Revision' }), opening.revision)}
      </dl>

      {opening.validation_warnings.length > 0 && (
        <ul className="space-y-1 rounded border border-semantic-warning/40 bg-semantic-warning/10 p-2" data-testid="opening-warnings">
          {opening.validation_warnings.map((w, i) => (
            <li key={`${w.rule_id}-${i}`} className="flex gap-2">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-semantic-warning" />
              <span>{w.message}</span>
            </li>
          ))}
        </ul>
      )}

      {opening.allowed_transitions.length > 0 && (
        <div className="space-y-2">
          <textarea
            className="oe-input w-full"
            rows={2}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder={t('openings.note_placeholder', { defaultValue: 'Note for the history (optional)' })}
          />
          <div className="flex flex-wrap gap-2">
            {opening.allowed_transitions.map((to) => (
              <Button key={to} size="sm" variant={to === 'rejected' || to === 'withdrawn' ? 'secondary' : 'primary'} loading={move.isPending && move.variables === to} onClick={() => move.mutate(to)}>
                {t(`openings.transition.${to}`, { defaultValue: to.replace(/_/g, ' ') })}
              </Button>
            ))}
          </div>
        </div>
      )}

      {(opening.status === 'built' || opening.status === 'approved' || opening.status === 'approved_with_changes') && (
        <div className="flex flex-wrap gap-2">
          {opening.inspection_id ? (
            <Link className="text-oe-blue hover:underline" to="/inspections">
              {t('openings.inspection_linked', { defaultValue: 'Inspection created' })}
            </Link>
          ) : (
            <Button size="sm" variant="secondary" onClick={() => handoff.mutate('inspection')} loading={handoff.isPending}>
              {t('openings.action.handoff_inspection', { defaultValue: 'Create inspection' })}
            </Button>
          )}
          {!opening.punch_item_id && (
            <Button size="sm" variant="secondary" onClick={() => handoff.mutate('punch')} loading={handoff.isPending}>
              {t('openings.action.handoff_punch', { defaultValue: 'Add to punch list' })}
            </Button>
          )}
        </div>
      )}

      <div>
        <h3 className="mb-1 font-medium">{t('openings.history', { defaultValue: 'History' })}</h3>
        <ol className="space-y-1 text-xs" data-testid="opening-history">
          {[...opening.history].reverse().map((h, i) => (
            <li key={i} className="flex flex-wrap gap-x-2">
              <span className="text-content-tertiary">
                <bdi dir="ltr">{new Date(h.ts).toLocaleString(i18n.language)}</bdi>
              </span>
              <span>r{h.rev}</span>
              <span>{h.to_status ? t(`openings.status.${h.to_status}`, { defaultValue: h.to_status }) : t(`openings.history_action.${h.action}`, { defaultValue: h.action })}</span>
              {h.note && <span className="text-content-secondary">{h.note}</span>}
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}

export default function OpeningsPage() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { openingId } = useParams<{ openingId?: string }>();
  const addToast = useToastStore((s) => s.addToast);
  const projectId = useProjectContextStore((s) => s.activeProjectId);
  const [tab, setTab] = useState<Tab>('requests');
  const [status, setStatus] = useState<OpeningStatus | ''>('');
  const [level, setLevel] = useState('');
  const [q, setQ] = useState('');
  const [newOpen, setNewOpen] = useState(false);

  const enabled = !!projectId;
  const stats = useQuery({ queryKey: ['openings', 'stats', projectId], queryFn: () => openingsApi.stats(projectId!), enabled });
  const list = useQuery({
    queryKey: ['openings', 'list', projectId, status, level, q],
    queryFn: () => openingsApi.list(projectId!, { status: status ? [status] : undefined, level, q }),
    enabled,
  });
  const register = useQuery({
    queryKey: ['openings', 'register', projectId],
    queryFn: () => openingsApi.list(projectId!, { status: ['approved', 'approved_with_changes', 'built', 'verified'] }),
    enabled: enabled && tab === 'register',
  });
  const detail = useQuery({ queryKey: ['openings', 'detail', openingId], queryFn: () => openingsApi.get(openingId!), enabled: !!openingId });

  const refresh = () => void qc.invalidateQueries({ queryKey: ['openings'] });
  const fail = (e: unknown) => addToast({ type: 'error', title: getErrorMessage(e) });
  const fileToCde = useMutation({
    mutationFn: () => openingsApi.fileRegister(projectId!, lang),
    onSuccess: (r) => addToast({ type: 'success', title: t('openings.toast.filed', { defaultValue: 'Register filed in documents: {{name}}', name: r.name }) }),
    onError: fail,
  });
  const groups = useMemo(() => groupRegister(register.data?.items ?? []), [register.data]);

  const title = t('openings.title', { defaultValue: 'Openings' });
  if (!projectId) {
    return (
      <div className="space-y-4">
        <PageHeader srTitle={title} />
        <EmptyState icon={<SquareDashed size={24} />} title={t('openings.no_project', { defaultValue: 'Open a project to see its opening requests.' })} />
      </div>
    );
  }

  const s = stats.data;
  const kpis = [
    { key: 'open', label: t('openings.kpi.open', { defaultValue: 'Open requests' }), value: String(s?.open ?? 0), icon: SquareDashed },
    { key: 'awaiting', label: t('openings.kpi.awaiting', { defaultValue: 'Awaiting decision' }), value: String(s?.awaiting_decision ?? 0), icon: Clock },
    { key: 'overdue', label: t('openings.kpi.overdue', { defaultValue: 'Overdue' }), value: String(s?.overdue ?? 0), icon: AlertTriangle },
    {
      key: 'avg',
      label: t('openings.kpi.avg_days', { defaultValue: 'Avg. days to decision' }),
      value: s?.avg_approval_days != null ? fmtFixed(s.avg_approval_days, 1) : '-',
      icon: Gauge,
    },
  ];

  const actions = (
    <div className="flex flex-wrap gap-2">
      <Button variant="primary" icon={<Plus size={16} />} onClick={() => setNewOpen(true)} data-testid="openings-new">
        {t('openings.action.new', { defaultValue: 'New request' })}
      </Button>
      <Button variant="secondary" icon={<FileDown size={16} />} onClick={() => openingsApi.downloadRegister(projectId, 'xlsx', lang).catch(fail)}>
        {t('openings.action.export_xlsx', { defaultValue: 'Register (Excel)' })}
      </Button>
      <Button variant="secondary" icon={<FolderUp size={16} />} loading={fileToCde.isPending} onClick={() => fileToCde.mutate()}>
        {t('openings.action.file_cde', { defaultValue: 'File register in documents' })}
      </Button>
      <Button variant="secondary" icon={<Share2 size={16} />} onClick={() => openingsApi.downloadBcf(projectId).catch(fail)}>
        {t('openings.action.export_bcf', { defaultValue: 'Export BCF' })}
      </Button>
      <IssueHubLink />
    </div>
  );

  const rows = list.data?.items ?? [];
  const tabBtn = (id: Tab, label: string) => (
    <button
      type="button"
      role="tab"
      aria-selected={tab === id}
      onClick={() => setTab(id)}
      className={`border-b-2 px-3 py-2 text-sm ${tab === id ? 'border-oe-blue text-oe-blue' : 'border-transparent text-content-secondary'}`}
    >
      {label}
    </button>
  );

  return (
    <div className="space-y-4">
      <Breadcrumb items={[{ label: t('sidebar.group.coordination', { defaultValue: 'Model Coordination' }) }, { label: title }]} />
      <PageHeader srTitle={title} actions={actions} />
      <KpiBand items={kpis} columns={4} size="sm" />

      <div role="tablist" className="flex gap-1 border-b border-border-light">
        {tabBtn('requests', t('openings.tab.requests', { defaultValue: 'Requests' }))}
        {tabBtn('register', t('openings.tab.register', { defaultValue: 'Approved register' }))}
      </div>

      {tab === 'requests' ? (
        <Card>
          <div className="flex flex-wrap gap-2 p-3">
            <select className="oe-select" value={status} onChange={(e) => setStatus(e.target.value as OpeningStatus | '')} aria-label={t('openings.filter.status', { defaultValue: 'Status' })}>
              <option value="">{t('openings.filter.all_statuses', { defaultValue: 'All statuses' })}</option>
              {OPENING_STATUSES.map((st) => (
                <option key={st} value={st}>
                  {t(`openings.status.${st}`, { defaultValue: st.replace(/_/g, ' ') })}
                </option>
              ))}
            </select>
            <input className="oe-input" value={level} onChange={(e) => setLevel(e.target.value)} placeholder={t('openings.field.level', { defaultValue: 'Level' })} />
            <input className="oe-input" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t('openings.filter.search', { defaultValue: 'Search number or title' })} />
          </div>
          {list.isLoading ? (
            <Skeleton className="h-40" />
          ) : rows.length === 0 ? (
            <EmptyState
              icon={<SquareDashed size={24} />}
              title={t('openings.empty', { defaultValue: 'No opening requests yet' })}
              description={t('openings.empty_hint', { defaultValue: 'Create one here, or from a clash, a BCF topic or a mark-up.' })}
            />
          ) : (
            <table className="w-full text-sm" data-testid="openings-table">
              <thead className="text-start text-content-secondary">
                <tr>
                  <th className="p-2 text-start">{t('openings.field.number', { defaultValue: 'No.' })}</th>
                  <th className="p-2 text-start">{t('openings.field.title', { defaultValue: 'Title' })}</th>
                  <th className="p-2 text-start">{t('openings.field.host_element', { defaultValue: 'Host element' })}</th>
                  <th className="p-2 text-start">{t('openings.field.size', { defaultValue: 'Size' })}</th>
                  <th className="p-2 text-start">{t('openings.field.level', { defaultValue: 'Level' })}</th>
                  <th className="p-2 text-start">{t('openings.field.status', { defaultValue: 'Status' })}</th>
                  <th className="p-2 text-start">{t('openings.field.due', { defaultValue: 'Decision due' })}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((o) => (
                  <tr key={o.id} className="cursor-pointer border-t border-border-light hover:bg-surface-secondary" onClick={() => navigate(`/openings/${o.id}`)}>
                    <td className="p-2 font-mono"><bdi dir="ltr">{o.number}</bdi></td>
                    <td className="p-2">{o.title}</td>
                    <td className="p-2">{o.host_element_name || o.host_stable_id || '-'}</td>
                    <td className="p-2"><bdi dir="ltr">{sizeLabel(o)}</bdi></td>
                    <td className="p-2">{o.level || '-'}</td>
                    <td className="p-2"><StatusBadge status={o.status} /></td>
                    <td className={`p-2 ${isOverdueOpening(o) ? 'text-semantic-error' : ''}`}>{o.due_date || '-'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      ) : (
        <div className="space-y-3" data-testid="openings-register">
          {register.isLoading ? (
            <Skeleton className="h-40" />
          ) : groups.length === 0 ? (
            <EmptyState icon={<SquareDashed size={24} />} title={t('openings.register_empty', { defaultValue: 'No approved openings yet' })} />
          ) : (
            groups.map((g) => (
              <Card key={g.level || '-'}>
                <h3 className="p-3 font-medium">{g.level || t('openings.no_level', { defaultValue: 'No level' })}</h3>
                {g.hosts.map((hgrp) => (
                  <div key={hgrp.host || '-'} className="border-t border-border-light p-3">
                    <div className="mb-1 text-content-secondary">{hgrp.host || t('openings.no_host', { defaultValue: 'No host element' })}</div>
                    <ul className="space-y-1">
                      {hgrp.items.map((o) => (
                        <li key={o.id} className="flex flex-wrap items-center gap-2">
                          <button type="button" className="font-mono text-oe-blue hover:underline" onClick={() => navigate(`/openings/${o.id}`)}>
                            <bdi dir="ltr">{o.number}</bdi>
                          </button>
                          <bdi dir="ltr">{sizeLabel(o)}</bdi>
                          <span>{t(`openings.system.${o.penetrating_system}`, { defaultValue: o.penetrating_system })}</span>
                          {(o.fire_rating_required || o.host_fire_rating) && <Badge size="sm" variant="warning">{o.fire_rating_required || o.host_fire_rating}</Badge>}
                          <StatusBadge status={o.status} />
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
              </Card>
            ))
          )}
        </div>
      )}

      <SideDrawer
        open={!!openingId}
        onClose={() => navigate('/openings')}
        title={detail.data ? `${detail.data.number} ${detail.data.title}` : ''}
        widthClass="max-w-2xl"
      >
        {detail.isLoading && <Skeleton className="h-64" />}
        {detail.data && <OpeningDetail opening={detail.data} onChanged={refresh} />}
      </SideDrawer>

      <SideDrawer open={newOpen} onClose={() => setNewOpen(false)} title={t('openings.action.new', { defaultValue: 'New request' })}>
        <NewOpeningForm
          projectId={projectId}
          onDone={(o) => {
            setNewOpen(false);
            refresh();
            navigate(`/openings/${o.id}`);
          }}
        />
      </SideDrawer>
    </div>
  );
}
