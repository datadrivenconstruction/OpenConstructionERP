// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * One page per reinforced member, for the engineer who checks it on site: its bars,
 * cutting list, tie zones, drawing revision and inspections. Every count and weight
 * comes from the backend; this page only shows them.
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, ArrowLeft, CheckCircle2, ExternalLink, Pencil, Plus, Printer, Trash2, X } from 'lucide-react';
import {
  Badge,
  Breadcrumb,
  Button,
  Card,
  EmptyState,
  PageHeader,
  Skeleton,
  WideModal,
  WideModalField,
  WideModalSection,
} from '@/shared/ui';
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog';
import { getErrorMessage } from '@/shared/lib/api';
import { normalizeRole, ROLE_RANK } from '@/shared/lib/roles';
import { useAuthStore } from '@/stores/useAuthStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useToastStore } from '@/stores/useToastStore';
import { fmtList } from '@/shared/lib/formatters';
import {
  createMember,
  deleteMember,
  fetchMemberOptions,
  fetchMemberPage,
  linkMemberBars,
  unlinkMemberBar,
  updateMember,
  type BbsEntry,
  type MemberFinding,
  type MemberInput,
  type MemberPageData,
} from './bbsApi';

type TFn = (k: string, o?: Record<string, unknown>) => string;

/** "3000.0" reads as 3000; the value itself is not rounded. */
const mm = (v: string | null | undefined) => (v == null ? '' : v.includes('.') ? v.replace(/\.?0+$/, '') : v);

/** The finding in the reader's language, from the figures the rule returned. */
function findingText(f: MemberFinding, t: TFn): string {
  const d = f.details;
  switch (f.rule_id.replace('rebar_member.', '')) {
    case 'tie_count_matches_zones':
      return t('rebar_schedule.member_finding_ties', {
        defaultValue: 'Tie {{mark}}: the zones need {{expected}} per member, the schedule has {{scheduled}}.',
        mark: d.bar_mark,
        expected: d.expected,
        scheduled: d.scheduled,
      });
    case 'zones_divide_evenly':
      return t('rebar_schedule.member_finding_uneven', {
        defaultValue:
          'Zone {{zone}}: {{length}} mm is not a multiple of {{spacing}} mm. Counted as {{spaces}} spaces of {{actual}} mm.',
        zone: d.zone,
        length: d.length_mm,
        spacing: d.spacing_mm,
        spaces: d.spaces,
        actual: d.actual_spacing_mm,
      });
    case 'zones_cover_height':
      return t('rebar_schedule.member_finding_length', {
        defaultValue: 'The tie zones add up to {{zones}} mm, the member is {{length}} mm long.',
        zones: d.zones_mm,
        length: d.length_mm,
      });
    case 'drawing_current':
      return t('rebar_schedule.member_finding_drawing', {
        defaultValue: 'Drawing {{number}} has changed: this page uses revision {{used}}, the current one is {{current}}.',
        number: d.number || '-',
        used: d.revision || '-',
        current: d.current_revision || '-',
      });
    default:
      return f.message;
  }
}

function inspectionStatus(status: string, t: TFn): string {
  switch (status) {
    case 'draft':
      return t('construction_control.material_status.draft', { defaultValue: 'Draft' });
    case 'scheduled':
      return t('inspections.status_scheduled', { defaultValue: 'Scheduled' });
    case 'in_progress':
      return t('inspections.status_in_progress', { defaultValue: 'In progress' });
    case 'passed':
      return t('inspections.stat_passed', { defaultValue: 'Passed' });
    case 'failed':
      return t('inspections.status_failed', { defaultValue: 'Failed' });
    case 'closed':
      return t('punch.status_closed', { defaultValue: 'Closed' });
    case 'void':
      return t('compliance.status.void', { defaultValue: 'Void' });
    default:
      return status.replace(/_/g, ' ');
  }
}

/** The member lying on its side, one line per tie, zone lengths to scale. */
function TieDiagram({ layout }: { layout: NonNullable<MemberPageData['layout']> }) {
  const { t } = useTranslation();
  const total = Number(layout.total_length_mm);
  const W = 1000;
  let at = 0;
  const zones = layout.zones.map((z) => {
    const start = at;
    const width = (Number(z.length_mm) / total) * W;
    at += width;
    return { ...z, start, width };
  });
  // A very long member would draw thousands of lines on top of each other.
  const step = Math.max(1, Math.ceil(layout.tie_count / 250));
  return (
    <div>
      <svg
        viewBox={`-4 0 ${W + 8} 80`}
        className="h-16 w-full"
        preserveAspectRatio="none"
        role="img"
        aria-label={t('rebar_schedule.member_tie_zones', { defaultValue: 'Tie zones' })}
      >
        <rect x={0} y={4} width={W} height={72} fill="none" stroke="currentColor" vectorEffect="non-scaling-stroke" />
        {zones.map((z, i) => (
          <g key={i}>
            {Array.from({ length: z.spaces + 1 }, (_, n) => n)
              .filter((n) => n % step === 0 || n === z.spaces)
              .map((n) => (
                <line
                  key={n}
                  x1={z.start + (n / z.spaces) * z.width}
                  x2={z.start + (n / z.spaces) * z.width}
                  y1={10}
                  y2={70}
                  stroke="currentColor"
                  strokeWidth={n === 0 || n === z.spaces ? 2 : 1}
                  vectorEffect="non-scaling-stroke"
                />
              ))}
          </g>
        ))}
      </svg>
      <div className="mt-1 flex text-2xs text-content-secondary" dir="ltr" aria-hidden="true">
        {zones.map((z, i) => (
          <span key={i} className="truncate text-center tabular-nums" style={{ width: `${(z.width / W) * 100}%` }}>
            {mm(z.length_mm)} @ {mm(z.spacing_mm)}
          </span>
        ))}
      </div>
    </div>
  );
}

function BarsTable({
  bars,
  picked,
  onPick,
  onRemove,
}: {
  bars: BbsEntry[];
  picked?: Set<string>;
  onPick?: (id: string) => void;
  onRemove?: (id: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="overflow-x-auto">
      <table className="oe-table">
        <thead>
          <tr className="text-2xs uppercase text-content-tertiary">
            {onPick && <th />}
            <th>{t('rebar_schedule.bbs_bar_mark', { defaultValue: 'Bar mark' })}</th>
            <th>{t('rebar_schedule.bbs_shape', { defaultValue: 'Shape code' })}</th>
            <th className="text-end">{t('rebar_schedule.bbs_diameter', { defaultValue: 'Dia (mm)' })}</th>
            <th className="text-end">{t('rebar_schedule.bbs_members_count', { defaultValue: 'Members' })}</th>
            <th className="text-end">{t('rebar_schedule.bbs_bars_per_member', { defaultValue: 'Bars each' })}</th>
            <th className="text-end">{t('rebar_schedule.bbs_cut_length', { defaultValue: 'Cut length (mm)' })}</th>
            <th className="text-end">{t('rebar_schedule.member_lap', { defaultValue: 'Lap (mm)' })}</th>
            <th className="text-end">{t('rebar_schedule.bbs_weight', { defaultValue: 'Weight (kg)' })}</th>
            {onRemove && <th className="no-print" />}
          </tr>
        </thead>
        <tbody>
          {bars.map((b) => (
            <tr key={b.id}>
              {onPick && (
                <td>
                  <input
                    type="checkbox"
                    aria-label={b.bar_mark}
                    checked={picked?.has(b.id) ?? false}
                    onChange={() => onPick(b.id)}
                  />
                </td>
              )}
              <td dir="ltr">{b.bar_mark}</td>
              <td dir="ltr">{b.shape_code}</td>
              <td className="text-end tabular-nums" dir="ltr">{b.diameter_mm}</td>
              <td className="text-end tabular-nums" dir="ltr">{b.members_count}</td>
              <td className="text-end tabular-nums" dir="ltr">{b.bars_per_member}</td>
              <td className="text-end tabular-nums" dir="ltr">{mm(b.cut_length_mm)}</td>
              <td className="text-end tabular-nums" dir="ltr">{mm(b.lap_length_mm) || '-'}</td>
              <td className="text-end tabular-nums" dir="ltr">{b.weight_kg}</td>
              {onRemove && (
                <td className="no-print text-end">
                  <button
                    type="button"
                    className="p-1.5 text-content-tertiary hover:text-semantic-error"
                    aria-label={t('common.remove', { defaultValue: 'Remove' })}
                    title={t('common.remove', { defaultValue: 'Remove' })}
                    onClick={() => onRemove(b.id)}
                  >
                    <X size={14} />
                  </button>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const num = (v: string) => v.trim().replace(',', '.');

/** Set up or edit the member. Ties are picked from its own bars, so a mark cannot be mistyped. */
function MemberForm({
  projectId,
  page,
  bars,
  busy,
  onClose,
  onSave,
}: {
  projectId: string;
  page: MemberPageData;
  bars: BbsEntry[];
  busy: boolean;
  onClose: () => void;
  onSave: (input: MemberInput) => void;
}) {
  const { t } = useTranslation();
  const m = page.member;
  const optionsQ = useQuery({
    queryKey: ['rebar-member', 'options', projectId],
    queryFn: () => fetchMemberOptions(projectId),
  });
  const [f, setF] = useState({
    name: page.name,
    width_mm: mm(m?.width_mm),
    depth_mm: mm(m?.depth_mm),
    length_mm: mm(m?.length_mm),
    cover_mm: mm(m?.cover_mm),
    lap_note: m?.lap_note ?? '',
    sheet_id: m?.sheet_id ?? '',
  });
  const [zones, setZones] = useState(
    m?.tie_zones.length
      ? m.tie_zones.map((z) => ({ length_mm: mm(z.length_mm), spacing_mm: mm(z.spacing_mm) }))
      : [{ length_mm: '', spacing_mm: '' }],
  );
  const [ties, setTies] = useState<Record<string, string>>(
    Object.fromEntries((m?.ties ?? []).map((x) => [x.bar_mark, String(x.per_set)])),
  );
  const [inspections, setInspections] = useState(new Set(m?.inspection_ids ?? []));

  const filled = zones.filter((z) => z.length_mm.trim() || z.spacing_mm.trim());
  const zonesOk = filled.every((z) => Number(num(z.length_mm)) > 0 && Number(num(z.spacing_mm)) >= 10);
  const numbersOk = [f.width_mm, f.depth_mm, f.length_mm, f.cover_mm].every((v) => v.trim() === '' || Number(num(v)) >= 0);
  const ok = f.name.trim() !== '' && zonesOk && numbersOk;
  const sheets = optionsQ.data?.sheets ?? [];
  // The sheet in use may have been replaced, so the list of current sheets no longer has it.
  const usedMissing = f.sheet_id !== '' && !sheets.some((s) => s.id === f.sheet_id);

  const submit = () => {
    const input: MemberInput = {
      name: f.name.trim(),
      width_mm: num(f.width_mm) || null,
      depth_mm: num(f.depth_mm) || null,
      length_mm: num(f.length_mm) || null,
      cover_mm: num(f.cover_mm) || null,
      lap_note: f.lap_note.trim() || null,
      sheet_id: f.sheet_id || null,
      tie_zones: filled.map((z) => ({ length_mm: num(z.length_mm), spacing_mm: num(z.spacing_mm) })),
      ties: Object.entries(ties).map(([bar_mark, n]) => ({ bar_mark, per_set: Math.max(1, Math.trunc(Number(n)) || 1) })),
      inspection_ids: [...inspections],
    };
    onSave(input);
  };

  const size = (key: 'width_mm' | 'depth_mm' | 'length_mm' | 'cover_mm', label: string) => (
    <WideModalField label={label} htmlFor={`member-${key}`}>
      <input
        id={`member-${key}`}
        className="oe-input"
        dir="ltr"
        inputMode="decimal"
        value={f[key]}
        onChange={(e) => setF({ ...f, [key]: e.target.value })}
      />
    </WideModalField>
  );

  return (
    <WideModal
      open
      onClose={onClose}
      busy={busy}
      size="lg"
      title={
        m
          ? t('common.edit', { defaultValue: 'Edit' })
          : t('rebar_schedule.member_set_up', { defaultValue: 'Set up member' })
      }
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button variant="primary" onClick={submit} loading={busy} disabled={!ok || busy} data-testid="member-save">
            {t('common.save', { defaultValue: 'Save' })}
          </Button>
        </>
      }
    >
      <WideModalSection columns={2}>
        <WideModalField label={t('rebar_schedule.bbs_member', { defaultValue: 'Member' })} required htmlFor="member-name" span={2}>
          <input
            id="member-name"
            className="oe-input"
            maxLength={120}
            value={f.name}
            onChange={(e) => setF({ ...f, name: e.target.value })}
          />
        </WideModalField>
        {size('width_mm', t('openings.field.width', { defaultValue: 'Width (mm)' }))}
        {size('depth_mm', `${t('takeoff.io.role_depth', { defaultValue: 'Depth' })} (mm)`)}
        {size('length_mm', t('rebar_schedule.member_length', { defaultValue: 'Height or length (mm)' }))}
        {size('cover_mm', t('rebar_schedule.member_cover', { defaultValue: 'Concrete cover (mm)' }))}
      </WideModalSection>

      <WideModalSection
        columns={1}
        title={t('rebar_schedule.member_tie_zones', { defaultValue: 'Tie zones' })}
        description={t('rebar_schedule.member_zones_hint', {
          defaultValue: 'From the bottom or the left end, as drawn. The number of ties is counted from these.',
        })}
      >
        {zones.map((z, i) => (
          <div key={i} className="flex items-center gap-2">
            {(['length_mm', 'spacing_mm'] as const).map((key) => {
              const label =
                key === 'length_mm'
                  ? t('rebar_schedule.bbs_length', { defaultValue: 'Length (mm)' })
                  : t('rebar_schedule.bbs_spacing', { defaultValue: 'Spacing (mm)' });
              return (
                <input
                  key={key}
                  className="oe-input"
                  dir="ltr"
                  inputMode="decimal"
                  placeholder={label}
                  aria-label={`${label} ${i + 1}`}
                  value={z[key]}
                  onChange={(e) => setZones(zones.map((o, n) => (n === i ? { ...o, [key]: e.target.value } : o)))}
                />
              );
            })}
            <button
              type="button"
              className="p-1.5 text-content-tertiary hover:text-semantic-error"
              aria-label={t('common.remove', { defaultValue: 'Remove' })}
              onClick={() => setZones(zones.filter((_, n) => n !== i))}
            >
              <X size={14} />
            </button>
          </div>
        ))}
        <div>
          <Button
            variant="secondary"
            size="sm"
            icon={<Plus size={14} />}
            onClick={() => setZones([...zones, { length_mm: '', spacing_mm: '' }])}
          >
            {t('common.add', { defaultValue: 'Add' })}
          </Button>
        </div>
      </WideModalSection>

      {bars.length > 0 && (
        <WideModalSection
          columns={1}
          title={t('rebar_schedule.member_which_ties', { defaultValue: 'Which bars are ties?' })}
          description={t('rebar_schedule.member_which_ties_hint', {
            defaultValue: 'Tick outer and inner ties and say how many of each sit at one tie position.',
          })}
        >
          {bars.map((b) => (
            <div key={b.id} className="flex items-center gap-3 text-sm">
              <label className="flex flex-1 items-center gap-2" dir="ltr">
                <input
                  type="checkbox"
                  checked={b.bar_mark in ties}
                  onChange={(e) => {
                    const next = { ...ties };
                    if (e.target.checked) next[b.bar_mark] = '1';
                    else delete next[b.bar_mark];
                    setTies(next);
                  }}
                />
                {b.bar_mark} · {'Ø'}
                {b.diameter_mm} · {mm(b.cut_length_mm)} mm
              </label>
              {b.bar_mark in ties && (
                <input
                  type="number"
                  min={1}
                  dir="ltr"
                  className="oe-input w-24"
                  aria-label={`${t('rebar_schedule.member_which_ties', { defaultValue: 'Which bars are ties?' })} ${b.bar_mark}`}
                  value={ties[b.bar_mark]}
                  onChange={(e) => setTies({ ...ties, [b.bar_mark]: e.target.value })}
                />
              )}
            </div>
          ))}
        </WideModalSection>
      )}

      <WideModalSection columns={1}>
        <WideModalField label={t('rebar_schedule.member_laps', { defaultValue: 'Lap positions' })} htmlFor="member-laps">
          <textarea
            id="member-laps"
            className="oe-input"
            rows={2}
            maxLength={2000}
            value={f.lap_note}
            onChange={(e) => setF({ ...f, lap_note: e.target.value })}
          />
        </WideModalField>
        <WideModalField
          label={t('rebar_schedule.bbs_drawing', { defaultValue: 'Drawing' })}
          htmlFor="member-sheet"
          hint={
            optionsQ.data && sheets.length === 0
              ? t('rebar_schedule.member_no_sheets', {
                  defaultValue: 'No drawing sheets in this project yet. Upload drawings in Documents.',
                })
              : undefined
          }
        >
          <select
            id="member-sheet"
            className="oe-input"
            value={f.sheet_id}
            onChange={(e) => setF({ ...f, sheet_id: e.target.value })}
          >
            <option value="">{t('common.none', { defaultValue: 'None' })}</option>
            {usedMissing && (
              <option value={f.sheet_id}>
                {[page.drawing?.number, page.drawing?.revision].filter(Boolean).join(' · ') || '-'}
              </option>
            )}
            {sheets.map((s) => (
              <option key={s.id} value={s.id}>
                {[s.sheet_number, s.revision, s.sheet_title].filter(Boolean).join(' · ') || '-'}
              </option>
            ))}
          </select>
        </WideModalField>
      </WideModalSection>

      {(optionsQ.data?.inspections.length ?? 0) > 0 && (
        <WideModalSection columns={1} title={t('deadlines.module.inspections', { defaultValue: 'Inspections' })}>
          <div className="max-h-48 space-y-1 overflow-y-auto">
            {optionsQ.data?.inspections.map((i) => (
              <label key={i.id} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={inspections.has(i.id)}
                  onChange={() => {
                    const next = new Set(inspections);
                    if (!next.delete(i.id)) next.add(i.id);
                    setInspections(next);
                  }}
                />
                <span dir="ltr">{i.inspection_number}</span> {i.title}
              </label>
            ))}
          </div>
        </WideModalSection>
      )}
    </WideModal>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-2xs uppercase text-content-tertiary">{label}</dt>
      <dd className="text-lg font-semibold tabular-nums text-content-primary" dir="ltr">
        {value || '-'}
      </dd>
    </div>
  );
}

export function MemberPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const params = useParams<{ projectId?: string }>();
  const activeProjectId = useProjectContextStore((s) => s.activeProjectId);
  const projectName = useProjectContextStore((s) => s.activeProjectName);
  const projectId = params.projectId ?? activeProjectId ?? '';
  const [search, setSearch] = useSearchParams();
  const id = search.get('id');
  const name = search.get('name') ?? '';
  const role = normalizeRole(useAuthStore((s) => s.userRole));
  const canEdit = (ROLE_RANK[role as keyof typeof ROLE_RANK] ?? 0) >= ROLE_RANK.editor;

  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  // Bars the person unticked; every bar of that name starts ticked.
  const [skipped, setSkipped] = useState<Set<string>>(new Set());

  const queryKey = ['rebar-member', projectId, id ?? `name:${name}`];
  const pageQ = useQuery({
    queryKey,
    queryFn: () => fetchMemberPage(projectId, id ? { id } : { name }),
    enabled: !!projectId && !!(id || name),
  });

  const onError = (e: unknown) =>
    addToast({
      type: 'error',
      title: t('rebar_schedule.bbs_save_failed', { defaultValue: 'Could not save' }),
      message: getErrorMessage(e),
    });
  const show = (data: MemberPageData) => {
    qc.setQueryData(queryKey, data);
    void qc.invalidateQueries({ queryKey: ['rebar-bbs'] });
    setSkipped(new Set());
    if (data.member && data.member.id !== id) {
      qc.setQueryData(['rebar-member', projectId, data.member.id], data);
      setSearch({ id: data.member.id }, { replace: true });
    }
  };

  const page = pageQ.data;
  const member = page?.member ?? null;
  const candidates = page?.candidates ?? [];
  const picked = candidates.filter((b) => !skipped.has(b.id));

  const save = useMutation({
    mutationFn: (input: MemberInput) =>
      member
        ? updateMember(member.id, input)
        : createMember({ ...input, project_id: projectId, entry_ids: picked.map((b) => b.id) }),
    onSuccess: (data) => {
      setEditing(false);
      show(data);
    },
    onError,
  });
  const change = useMutation({
    mutationFn: (run: () => Promise<MemberPageData>) => run(),
    onSuccess: show,
    onError,
  });
  const remove = useMutation({
    mutationFn: (memberId: string) => deleteMember(memberId),
    onSuccess: () => {
      setDeleting(false);
      const back = page?.name ?? name;
      void qc.invalidateQueries({ queryKey: ['rebar-bbs'] });
      void qc.invalidateQueries({ queryKey: ['rebar-member', projectId, `name:${back}`] });
      setSearch({ name: back }, { replace: true });
    },
    onError,
  });

  const listPath = params.projectId ? `/projects/${params.projectId}/rebar-schedule` : '/rebar-schedule';
  const backTo = `${listPath}?section=bbs`;
  const title = page?.name ?? name;

  if (!projectId || (!id && !name) || pageQ.isError) {
    return (
      <div className="space-y-5 animate-fade-in">
        <EmptyState
          title={
            pageQ.isError
              ? getErrorMessage(pageQ.error)
              : t('rebar_schedule.tab_bbs', { defaultValue: 'Bar bending schedule' })
          }
          action={
            <Link to={backTo} className="text-sm font-medium text-oe-blue-text hover:underline">
              {t('rebar_schedule.tab_bbs', { defaultValue: 'Bar bending schedule' })}
            </Link>
          }
        />
      </div>
    );
  }

  const togglePick = (barId: string) => {
    const next = new Set(skipped);
    if (!next.delete(barId)) next.add(barId);
    setSkipped(next);
  };

  const section = [member?.width_mm, member?.depth_mm].filter(Boolean).map((v) => mm(v)).join(' x ');
  const drawing = page?.drawing;

  return (
    <div className="space-y-5 animate-fade-in">
      <Breadcrumb
        items={[
          { label: t('rebar_schedule.title', { defaultValue: 'Rebar Schedule' }), to: listPath },
          { label: t('rebar_schedule.tab_bbs', { defaultValue: 'Bar bending schedule' }), to: backTo },
          { label: title },
        ]}
      />
      <PageHeader
        srTitle={title}
        subtitle={t('rebar_schedule.member_subtitle', {
          defaultValue: 'Everything needed to check this member on site: bars, cutting list, ties, drawing and inspections.',
        })}
        actions={
          <>
            <Button variant="secondary" size="sm" icon={<Printer size={14} />} onClick={() => window.print()} disabled={!page}>
              {t('siteLogistics.print', { defaultValue: 'Print' })}
            </Button>
            {member && canEdit && (
              <Button variant="primary" size="sm" icon={<Pencil size={14} />} onClick={() => setEditing(true)}>
                {t('common.edit', { defaultValue: 'Edit' })}
              </Button>
            )}
            {member && canEdit && (
              <Button variant="ghost" size="sm" icon={<Trash2 size={14} />} onClick={() => setDeleting(true)}>
                {t('common.delete', { defaultValue: 'Delete' })}
              </Button>
            )}
          </>
        }
      />
      <div className="print-header hidden">
        <h1>{title}</h1>
        <p>{projectName}</p>
      </div>
      <h2 className="no-print text-xl font-semibold text-content-primary">{title}</h2>

      {!page ? (
        <Skeleton className="h-48 w-full" />
      ) : (
        <>
          {page.findings.length > 0 && (
            <Card padding="sm">
              <ul className="space-y-1.5 text-sm" data-testid="member-findings">
                {page.findings.map((f, i) => (
                  <li key={i} className="flex items-start gap-2">
                    <AlertTriangle size={16} className="mt-0.5 shrink-0 text-semantic-warning" />
                    <span>{findingText(f, t)}</span>
                  </li>
                ))}
              </ul>
            </Card>
          )}

          {member && (
            <Card padding="sm">
              <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5">
                <Fact label={t('rebar_schedule.member_section', { defaultValue: 'Section (mm)' })} value={section} />
                <Fact
                  label={t('rebar_schedule.member_length', { defaultValue: 'Height or length (mm)' })}
                  value={mm(member.length_mm)}
                />
                <Fact
                  label={t('rebar_schedule.member_cover', { defaultValue: 'Concrete cover (mm)' })}
                  value={mm(member.cover_mm)}
                />
                <Fact
                  label={t('rebar_schedule.member_tie_positions', { defaultValue: 'Tie positions' })}
                  value={page.layout ? String(page.layout.tie_count) : ''}
                />
                <Fact
                  label={t('rebar_schedule.bbs_total_weight', { defaultValue: 'Total weight' })}
                  value={`${page.total_weight_kg} kg`}
                />
              </dl>
            </Card>
          )}

          {candidates.length > 0 && (
            <Card padding="sm" className="no-print">
              <h3 className="oe-card-title">
                {t('rebar_schedule.member_candidates', { defaultValue: 'Bars with this member name' })}
              </h3>
              <p className="mb-2 text-xs text-content-secondary">
                {t('rebar_schedule.member_candidates_hint', {
                  defaultValue: 'Check that these bars belong to this member. Untick any that do not.',
                })}
              </p>
              <BarsTable bars={candidates} picked={new Set(picked.map((b) => b.id))} onPick={togglePick} />
              {canEdit && (
                <div className="mt-3">
                  {member ? (
                    <Button
                      variant="primary"
                      size="sm"
                      disabled={picked.length === 0}
                      loading={change.isPending}
                      onClick={() => change.mutate(() => linkMemberBars(member.id, picked.map((b) => b.id)))}
                    >
                      {t('common.confirm', { defaultValue: 'Confirm' })}
                    </Button>
                  ) : (
                    <Button variant="primary" size="sm" onClick={() => setEditing(true)} data-testid="member-set-up">
                      {t('rebar_schedule.member_set_up', { defaultValue: 'Set up member' })}
                    </Button>
                  )}
                </div>
              )}
            </Card>
          )}

          {!member && candidates.length === 0 && (
            <EmptyState
              title={t('rebar_schedule.bbs_empty', { defaultValue: 'No bars yet' })}
              action={
                canEdit
                  ? {
                      label: t('rebar_schedule.member_set_up', { defaultValue: 'Set up member' }),
                      onClick: () => setEditing(true),
                    }
                  : undefined
              }
            />
          )}

          {member && (
            <>
              {page.layout && (
                <Card padding="sm">
                  <h3 className="oe-card-title mb-2">{t('rebar_schedule.member_tie_zones', { defaultValue: 'Tie zones' })}</h3>
                  <TieDiagram layout={page.layout} />
                  {page.tie_checks.length > 0 && (
                    <table className="oe-table-compact mt-3">
                      <thead>
                        <tr className="text-2xs uppercase text-content-tertiary">
                          <th>{t('rebar_schedule.bbs_bar_mark', { defaultValue: 'Bar mark' })}</th>
                          <th className="text-end">{t('rebar_schedule.member_needed', { defaultValue: 'Needed per member' })}</th>
                          <th className="text-end">{t('rebar_schedule.member_scheduled', { defaultValue: 'In the schedule' })}</th>
                          <th />
                        </tr>
                      </thead>
                      <tbody>
                        {page.tie_checks.map((c) => (
                          <tr key={c.bar_mark}>
                            <td dir="ltr">{c.bar_mark}</td>
                            <td className="text-end tabular-nums" dir="ltr">
                              {c.per_set > 1 ? `${page.layout?.tie_count} x ${c.per_set} = ${c.expected}` : c.expected}
                            </td>
                            <td className="text-end tabular-nums" dir="ltr">{c.scheduled}</td>
                            <td className="text-end">
                              {c.difference === 0 ? (
                                <CheckCircle2 size={16} className="inline text-semantic-success" />
                              ) : (
                                <Badge variant="warning">{c.difference > 0 ? `+${c.difference}` : c.difference}</Badge>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </Card>
              )}

              <Card padding="none">
                <h3 className="oe-card-title px-4 pt-3">{t('rebar_schedule.bbs_count', { defaultValue: 'Bars' })}</h3>
                {page.bars.length === 0 ? (
                  <EmptyState title={t('rebar_schedule.bbs_empty', { defaultValue: 'No bars yet' })} />
                ) : (
                  <BarsTable
                    bars={page.bars}
                    onRemove={
                      canEdit ? (barId) => change.mutate(() => unlinkMemberBar(member.id, barId)) : undefined
                    }
                  />
                )}
              </Card>

              {page.cutting_list.length > 0 && (
                <Card padding="none">
                  <h3 className="oe-card-title px-4 pt-3">
                    {t('rebar_schedule.cutting_list', { defaultValue: 'Cutting list' })}
                  </h3>
                  <div className="overflow-x-auto">
                    <table className="oe-table">
                      <thead>
                        <tr className="text-2xs uppercase text-content-tertiary">
                          <th>{t('rebar_schedule.bbs_diameter', { defaultValue: 'Dia (mm)' })}</th>
                          <th className="text-end">{t('rebar_schedule.bbs_cut_length', { defaultValue: 'Cut length (mm)' })}</th>
                          <th className="text-end">{t('boq.res_qty', { defaultValue: 'Qty' })}</th>
                          <th>{t('rebar_schedule.bbs_bar_mark', { defaultValue: 'Bar mark' })}</th>
                          <th className="text-end">{t('rebar_schedule.bbs_total_length', { defaultValue: 'Total length (m)' })}</th>
                          <th className="text-end">{t('rebar_schedule.bbs_weight', { defaultValue: 'Weight (kg)' })}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {page.cutting_list.map((r) => (
                          <tr key={`${r.diameter_mm}-${r.steel_grade}-${r.cut_length_mm}`}>
                            <td className="tabular-nums" dir="ltr">
                              {'Ø'}
                              {r.diameter_mm} {r.steel_grade}
                            </td>
                            <td className="text-end tabular-nums" dir="ltr">{mm(r.cut_length_mm)}</td>
                            <td className="text-end tabular-nums" dir="ltr">{r.pieces}</td>
                            <td dir="ltr">{fmtList(r.bar_marks)}</td>
                            <td className="text-end tabular-nums" dir="ltr">{r.total_length_m}</td>
                            <td className="text-end tabular-nums" dir="ltr">{r.weight_kg}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </Card>
              )}

              {member.lap_note && (
                <Card padding="sm">
                  <h3 className="oe-card-title mb-1">{t('rebar_schedule.member_laps', { defaultValue: 'Lap positions' })}</h3>
                  <p className="whitespace-pre-wrap text-sm">{member.lap_note}</p>
                </Card>
              )}

              <Card padding="sm">
                <h3 className="oe-card-title mb-1">{t('rebar_schedule.bbs_drawing', { defaultValue: 'Drawing' })}</h3>
                {!drawing || drawing.state === 'unlinked' ? (
                  <p className="text-sm text-content-secondary">
                    {t('rebar_schedule.member_drawing_unlinked', {
                      defaultValue: 'No drawing linked, so the revision is not checked.',
                    })}
                  </p>
                ) : (
                  <div className="flex flex-wrap items-center gap-2 text-sm">
                    <span className="font-medium" dir="auto">
                      {[drawing.number, drawing.title].filter(Boolean).join(' · ') || '-'}
                    </span>
                    <Badge variant={drawing.state === 'current' ? 'success' : 'warning'}>
                      {t('files.revision', { defaultValue: 'Revision' })} {drawing.revision || '-'}
                    </Badge>
                    {drawing.state === 'missing' && (
                      <span className="text-semantic-warning">
                        {t('rebar_schedule.member_drawing_missing', { defaultValue: 'This drawing was deleted.' })}
                      </span>
                    )}
                    {drawing.document_id && (
                      <Link
                        className="no-print inline-flex items-center gap-1 text-oe-blue-text hover:underline"
                        to={`/takeoff?doc=${encodeURIComponent(drawing.document_id)}&name=${encodeURIComponent(drawing.number ?? '')}`}
                      >
                        <ExternalLink size={14} />
                        {t('common.open', { defaultValue: 'Open' })}
                      </Link>
                    )}
                    {drawing.state === 'changed' && drawing.current_sheet_id && canEdit && (
                      <Button
                        variant="secondary"
                        size="sm"
                        loading={change.isPending}
                        onClick={() =>
                          change.mutate(() => updateMember(member.id, { sheet_id: drawing.current_sheet_id }))
                        }
                      >
                        {t('rebar_schedule.member_use_revision', {
                          defaultValue: 'Checked, use revision {{revision}}',
                          revision: drawing.current_revision || '-',
                        })}
                      </Button>
                    )}
                  </div>
                )}
              </Card>

              <Card padding="sm">
                <h3 className="oe-card-title mb-1">
                  {t('deadlines.module.inspections', { defaultValue: 'Inspections' })}
                </h3>
                {page.inspections.length === 0 ? (
                  <p className="text-sm text-content-secondary">
                    {t('common.none', { defaultValue: 'None' })}
                  </p>
                ) : (
                  <ul className="space-y-1.5 text-sm">
                    {page.inspections.map((i) => (
                      <li key={i.id} className="flex flex-wrap items-center gap-2">
                        <Link
                          to="/construction-control?tab=inspections"
                          className="font-medium text-oe-blue-text hover:underline"
                          dir="ltr"
                        >
                          {i.inspection_number}
                        </Link>
                        <span>{i.title}</span>
                        <Badge variant={i.status === 'passed' ? 'success' : i.status === 'failed' ? 'error' : 'neutral'}>
                          {inspectionStatus(i.status, t)}
                        </Badge>
                      </li>
                    ))}
                  </ul>
                )}
              </Card>
            </>
          )}
        </>
      )}

      <Link
        to={backTo}
        className="no-print inline-flex items-center gap-1 text-sm text-content-secondary hover:text-content-primary"
      >
        <ArrowLeft size={14} className="rtl:rotate-180" />
        {t('rebar_schedule.tab_bbs', { defaultValue: 'Bar bending schedule' })}
      </Link>

      {editing && page && (
        <MemberForm
          projectId={projectId}
          page={page}
          bars={member ? page.bars : picked}
          busy={save.isPending}
          onClose={() => setEditing(false)}
          onSave={(input) => save.mutate(input)}
        />
      )}
      <ConfirmDialog
        open={deleting}
        title={`${t('common.delete', { defaultValue: 'Delete' })}: ${title}`}
        message={t('rebar_schedule.member_delete_body', { defaultValue: 'Its bars stay in the bar bending schedule.' })}
        loading={remove.isPending}
        onCancel={() => setDeleting(false)}
        onConfirm={() => member && remove.mutate(member.id)}
      />
    </div>
  );
}
