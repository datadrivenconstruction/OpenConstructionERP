// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Split a bill into requests for quotation and tender packages: the bill on the
// left, the drafts on the right, everything created in one step.

import { useCallback, useDeferredValue, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import {
  DndContext,
  DragOverlay,
  PointerSensor,
  pointerWithin,
  useDroppable,
  useSensor,
  useSensors,
  type DragEndEvent,
  type DragStartEvent,
} from '@dnd-kit/core';
import clsx from 'clsx';
import { AlertTriangle, CircleDashed, FileSpreadsheet, Percent, Plus, Save, Search } from 'lucide-react';
import {
  Breadcrumb,
  Button,
  Card,
  ConfirmDialog,
  DismissibleInfo,
  EmptyState,
  ErrorState,
  KpiBand,
  SkeletonTable,
} from '@/shared/ui';
import { ChipBar } from '@/shared/ui/ChipBar';
import { PageHeader } from '@/shared/ui/PageHeader';
import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';
import { RequiresProject } from '@/shared/auth/RequiresProject';
import { useActiveProjectId } from '@/shared/hooks/useActiveProjectId';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { getErrorMessage } from '@/shared/lib/api';
import { subtractDecimalStrings } from '@/shared/lib/exactDecimal';
import { fmtNumber } from '@/shared/lib/formatters';
import { useHasPermission } from '@/shared/lib/permissionGates';
import { useToastStore } from '@/stores/useToastStore';
import { fetchProjectBoqs } from '../api';
import { categoryLabel } from '../BoqResourcePicker';
import {
  fetchTargets,
  fetchWorkspace,
  refusedDraft,
  saveRefusal,
  saveWorkspace,
  targetsQueryKey,
  type CreatedRequest,
  type RequestKind,
  type Workspace,
} from './api';
import { BoqRequestTree } from './BoqRequestTree';
import { BudgetSplitPanel } from './BudgetSplitPanel';
import { CreatedRequests } from './CreatedRequests';
import { loadDrafts, newDraft, storeDrafts } from './draftStore';
import {
  addItems,
  billStatus,
  draftProblem,
  draftedQuantities,
  indexBill,
  moveLine,
  parseRowId,
  pickItems,
  pruneDrafts,
  rowId,
  toPayload,
  visibleRows,
  type Draft,
  type Part,
  type TreeRow,
} from './model';
import { RequestDraftCard, type ExcessMap } from './RequestDraftCard';

const NEW_DRAFT = 'd:new';
const MAX_DRAFTS = 40;
/** Larger bills start with their sections closed. */
const OPEN_ALL_UP_TO = 300;

export function RequestWorkspacePage() {
  const { t } = useTranslation();
  const projectId = useActiveProjectId();
  const [params, setParams] = useSearchParams();
  const boqs = useQuery({
    queryKey: ['rfq-bidding', 'boqs', projectId],
    queryFn: () => fetchProjectBoqs(projectId),
    enabled: !!projectId,
    staleTime: 60_000,
  });
  const options = boqs.data ?? [];
  const asked = params.get('boq') ?? '';
  // The address may still name a bill of the project that was open before.
  const boqId = options.some((b) => b.id === asked) ? asked : (options[0]?.id ?? '');

  return (
    <div className="min-w-0 space-y-5 animate-fade-in">
      <Breadcrumb
        items={[
          { label: t('tenders.title', { defaultValue: 'Tenders' }), to: '/tenders' },
          { label: t('rfq_workspace.title', { defaultValue: 'Requests from the BOQ' }) },
        ]}
      />
      <PageHeader
        srTitle={t('rfq_workspace.title', { defaultValue: 'Requests from the BOQ' })}
        subtitle={t('rfq_workspace.subtitle', {
          defaultValue: 'Split the BOQ into requests for quotation and tender packages, and see what is still open.',
        })}
        actions={
          options.length > 1 ? (
            <select
              className="oe-select w-56"
              aria-label={t('rfq_bidding.boq_select_label', { defaultValue: 'BOQ' })}
              value={boqId}
              onChange={(e) =>
                setParams(
                  (prev) => {
                    prev.set('boq', e.target.value);
                    return prev;
                  },
                  { replace: true },
                )
              }
            >
              {options.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </select>
          ) : null
        }
      />
      {!projectId ? (
        <RequiresProject>{null}</RequiresProject>
      ) : boqs.isLoading ? (
        <Card>
          <SkeletonTable rows={8} columns={4} />
        </Card>
      ) : boqs.isError ? (
        <ErrorState
          title={t('rfq_workspace.load_failed', { defaultValue: 'The BOQ could not be loaded.' })}
          onRetry={() => boqs.refetch()}
        />
      ) : !boqId ? (
        <EmptyState
          icon={<FileSpreadsheet size={20} />}
          title={t('rfq_bidding.boq_none', { defaultValue: 'This project has no BOQ yet.' })}
        />
      ) : (
        <WorkspaceLoader key={boqId} boqId={boqId} startKind={params.get('kind') ?? ''} />
      )}
    </div>
  );
}

function WorkspaceLoader({ boqId, startKind }: { boqId: string; startKind: string }) {
  const { t } = useTranslation();
  const query = useQuery({ queryKey: ['request-workspace', boqId], queryFn: () => fetchWorkspace(boqId) });
  if (query.isLoading) {
    return (
      <Card>
        <SkeletonTable rows={8} columns={4} />
      </Card>
    );
  }
  if (!query.data) {
    return (
      <ErrorState
        title={t('rfq_workspace.load_failed', { defaultValue: 'The BOQ could not be loaded.' })}
        onRetry={() => query.refetch()}
      />
    );
  }
  return <WorkspaceView workspace={query.data} startKind={startKind} />;
}

function WorkspaceView({ workspace, startKind }: { workspace: Workspace; startKind: string }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const { confirm, setLoading: _setLoading, ...confirmProps } = useConfirm();
  const boqId = workspace.boq_id;

  const mayRfq = useHasPermission('rfq.create');
  const mayTender = useHasPermission('tendering.create');
  const allowed = useMemo<RequestKind[]>(
    () => [...(mayRfq ? (['rfq'] as const) : []), ...(mayTender ? (['tender_package'] as const) : [])],
    [mayRfq, mayTender],
  );
  const mayCreate = allowed.length > 0;
  // Subcontract work goes out as a tender package, everything else as an RFQ.
  const firstKind: RequestKind =
    startKind === 'subcontractor' && mayTender ? 'tender_package' : (allowed[0] ?? 'rfq');

  const index = useMemo(() => indexBill(workspace), [workspace]);
  const [drafts, setDrafts] = useState<Draft[]>(() => {
    const stored = loadDrafts(boqId);
    return stored.length > 0 ? stored : [newDraft(firstKind)];
  });
  const [activeId, setActiveId] = useState(() => drafts[0]!.id);
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [current, setCurrent] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() =>
    workspace.nodes.length <= OPEN_ALL_UP_TO
      ? new Set(workspace.nodes.filter((n) => !n.is_line).map((n) => rowId(n.id)))
      : new Set(),
  );
  const [search, setSearch] = useState('');
  const [kinds, setKinds] = useState<ReadonlySet<string>>(() => new Set(startKind ? [startKind] : []));
  const [openOnly, setOpenOnly] = useState(false);
  const [accepted, setAccepted] = useState(false);
  const [created, setCreated] = useState<CreatedRequest[]>([]);
  const [dragging, setDragging] = useState<string | null>(null);

  // Typing in a draft stays quick on a large bill: the totals follow a moment later.
  const shownDrafts = useDeferredValue(drafts);
  const shownSearch = useDeferredValue(search);
  const drafted = useMemo(() => draftedQuantities(shownDrafts, index), [shownDrafts, index]);
  const status = useMemo(() => billStatus(index, drafted), [index, drafted]);
  const saved = useMemo(() => billStatus(index, new Map()), [index]);
  const rows = useMemo(
    () => visibleRows(index, expanded, { search: shownSearch, kinds, openOnly }, status),
    [index, expanded, shownSearch, kinds, openOnly, status],
  );
  const excess = useMemo<ExcessMap>(() => {
    const map = new Map<string, Map<string, Part>>();
    for (const { node, part } of status.excesses) {
      const parts = map.get(node.id) ?? new Map<string, Part>();
      parts.set(part.component?.key ?? '', part);
      map.set(node.id, parts);
    }
    return map;
  }, [status]);
  const billKinds = useMemo(() => {
    const found = new Set(kinds);
    for (const line of index.lines) for (const c of line.components ?? []) found.add(c.category);
    return [...found].sort();
  }, [index, kinds]);

  const mayExtendRfq = useHasPermission('rfq.update');
  const mayExtendPackage = useHasPermission('tendering.update');
  const targetsQuery = useQuery({
    queryKey: targetsQueryKey(boqId),
    queryFn: () => fetchTargets(boqId),
    enabled: mayCreate,
  });
  const targets = useMemo(
    () => (targetsQuery.data ?? []).filter((x) => (x.kind === 'rfq' ? mayExtendRfq : mayExtendPackage)),
    [targetsQuery.data, mayExtendRfq, mayExtendPackage],
  );
  // A stored draft may name a request that was awarded or deleted since.
  useEffect(() => {
    if (!targetsQuery.data) return;
    const known = new Set(targets.map((x) => x.id));
    setDrafts((prev) =>
      prev.some((d) => d.target && !known.has(d.target.id))
        ? prev.map((d) => (d.target && !known.has(d.target.id) ? { ...d, target: undefined } : d))
        : prev,
    );
  }, [targets, targetsQuery.data]);

  useEffect(() => storeDrafts(boqId, drafts), [boqId, drafts]);

  // Somebody edited the bill: a draft cannot keep a row that is gone.
  useEffect(() => {
    const { drafts: kept, dropped } = pruneDrafts(drafts, index);
    if (dropped === 0) return;
    setDrafts(kept);
    addToast({
      type: 'warning',
      title: t('rfq_workspace.bill_changed', {
        defaultValue: 'The BOQ has changed: rows that no longer exist were removed from the drafts.',
      }),
    });
    // Only a new bill can make a row disappear.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [index]);

  // An accepted warning covers what was on screen, not what is added later.
  const excessCount = status.excesses.length;
  const excessKey = useMemo(
    () => status.excesses.map((e) => `${rowId(e.node.id, e.part.component?.key)}=${e.part.requested}`).join(),
    [status],
  );
  useEffect(() => setAccepted(false), [excessKey]);

  const nameOf = useCallback(
    (draft: Draft) =>
      draft.target?.title ||
      draft.title.trim() ||
      t('rfq_workspace.unnamed', { defaultValue: 'Request {{number}}', number: drafts.indexOf(draft) + 1 }),
    [drafts, t],
  );
  const active = drafts.find((d) => d.id === activeId) ?? drafts[0]!;

  const add = (ids: readonly string[], targetId: string) => {
    const target = targetId === NEW_DRAFT ? newDraft(active.kind) : drafts.find((d) => d.id === targetId);
    if (!target) return;
    const { items, skipped } = pickItems(ids, index, draftedQuantities(drafts, index), kinds);
    if (skipped > 0 || items.length === 0) {
      addToast({
        type: 'info',
        title:
          skipped > 0
            ? t('rfq_workspace.skipped', {
                defaultValue: 'Already requested and left out: {{number}}',
                number: skipped,
              })
            : t('rfq_workspace.nothing_to_add', { defaultValue: 'There is nothing here to request.' }),
      });
    }
    if (items.length === 0) return;
    const next = addItems(target, items);
    const only = ids.length === 1 ? parseRowId(ids[0]!) : null;
    if (!next.title && only) {
      const node = index.nodes.get(only.nodeId);
      const component = node?.components?.find((c) => c.key === only.resourceKey);
      next.title = (component?.name ?? node?.description ?? '').slice(0, 255);
    }
    setDrafts(targetId === NEW_DRAFT ? [...drafts, next] : drafts.map((d) => (d.id === target.id ? next : d)));
    setActiveId(target.id);
    setSelected(new Set());
    setCreated([]);
  };

  /** A picked row stands for the whole selection when it is part of it. */
  const withSelection = (id: string): string[] => (selected.has(id) ? [...selected] : [id]);

  const removeDraft = async (draft: Draft) => {
    if (draft.lines.length > 0) {
      const ok = await confirm({
        title: t('rfq_workspace.remove_draft', { defaultValue: 'Remove request' }),
        message: nameOf(draft),
        confirmLabel: t('rfq_workspace.remove_draft', { defaultValue: 'Remove request' }),
      });
      if (!ok) return;
    }
    setDrafts((prev) => {
      const rest = prev.filter((d) => d.id !== draft.id);
      return rest.length > 0 ? rest : [newDraft(firstKind)];
    });
  };

  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 6 } }));
  const onDragStart = (e: DragStartEvent) => {
    const row = e.active.data.current?.row as string | undefined;
    const count = row ? withSelection(row).length : 1;
    const name = String(e.active.data.current?.name ?? '');
    setDragging(count > 1 ? `${name} (+${count - 1})` : name);
  };
  const onDragEnd = (e: DragEndEvent) => {
    setDragging(null);
    const over = e.over ? String(e.over.id) : '';
    if (!over) return;
    const data = e.active.data.current as { row?: string; from?: string; line?: string } | undefined;
    const targetId = over === NEW_DRAFT ? NEW_DRAFT : over.slice(2);
    if (data?.row) {
      add(withSelection(data.row), targetId);
    } else if (data?.from && data.line) {
      const { from, line } = data;
      if (targetId === NEW_DRAFT) {
        if (drafts.length >= MAX_DRAFTS) return;
        const fresh = newDraft(drafts.find((d) => d.id === from)?.kind ?? active.kind);
        setDrafts(moveLine([...drafts, fresh], from, line, fresh.id));
        setActiveId(fresh.id);
      } else {
        setDrafts(moveLine(drafts, from, line, targetId));
      }
    }
  };

  const filled = drafts.filter((d) => d.lines.length > 0);
  const onlyNew = filled.every((d) => !d.target);
  const problem = filled.map(draftProblem).find((p) => p !== null) ?? null;
  const save = useMutation({
    mutationFn: () => saveWorkspace(boqId, filled.map(toPayload), accepted),
    onSuccess: async (result) => {
      setCreated(result.created);
      const fresh = newDraft(firstKind);
      setDrafts([fresh]);
      setActiveId(fresh.id);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['request-workspace', boqId] }),
        queryClient.invalidateQueries({ queryKey: ['rfq-bidding'] }),
        queryClient.invalidateQueries({ queryKey: ['tenders'] }),
        queryClient.invalidateQueries({ queryKey: ['tendering'] }),
      ]);
    },
    onError: (error) => {
      const refusal = saveRefusal(error);
      if (refusal === 'requested_twice' || refusal === 'bill_changed') {
        void queryClient.invalidateQueries({ queryKey: ['request-workspace', boqId] });
      }
    },
  });
  const saveError = (): string => {
    switch (saveRefusal(save.error)) {
      case 'requested_twice':
        return t('rfq_workspace.refused_twice', {
          defaultValue: 'Nothing was created: some quantities are already requested. Check the marked rows.',
        });
      case 'bill_changed':
        return t('rfq_workspace.refused_changed', {
          defaultValue: 'Nothing was created: the BOQ has changed. Check the drafts and save again.',
        });
      case 'currency_missing':
        return t('rfq_workspace.refused_currency', {
          defaultValue: 'Nothing was created: set the project currency in the project settings first.',
        });
      case 'draft_refused':
        return refusedDraft(save.error);
      default:
        return getErrorMessage(save.error);
    }
  };

  const toggleExpand = (row: TreeRow) =>
    setExpanded((prev) => {
      const next = new Set(prev);
      if (!next.delete(row.id)) next.add(row.id);
      return next;
    });
  const toggleSelect = (id: string) => {
    setCurrent(id);
    setSelected((prev) => {
      const next = new Set(prev);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  };
  const sections = workspace.nodes.filter((n) => !n.is_line).map((n) => rowId(n.id));
  const allOpen = sections.length > 0 && sections.every((id) => expanded.has(id));

  if (index.lines.length === 0) {
    return (
      <EmptyState
        icon={<FileSpreadsheet size={20} />}
        title={t('bim.boq_empty', { defaultValue: 'This BOQ has no positions yet' })}
        action={
          <Link className="text-sm text-oe-blue" to={`/boq/${encodeURIComponent(boqId)}`}>
            {t('match.wizard.openBoq', { defaultValue: 'Open the BOQ' })}
          </Link>
        }
      />
    );
  }

  const added = subtractDecimalStrings(status.valueRequested, saved.valueRequested) ?? '0';
  return (
    <>
      <DismissibleInfo
        storageKey="request-workspace"
        title={t('common.how_it_works', { defaultValue: 'How it works' })}
      >
        {t('rfq_workspace.intro_body', {
          defaultValue:
            'Drag sections, positions or resources into a request, or use the plus button. Keyboard: arrows move, Space selects, Enter adds. Nothing is sent: saving creates drafts that you check and issue later.',
        })}
      </DismissibleInfo>
      <KpiBand
        columns={4}
        items={[
          {
            key: 'coverage',
            label: t('rfq_workspace.kpi_coverage', { defaultValue: 'BOQ requested' }),
            value: `${fmtNumber(status.percent, 1)} %`,
            sub: (
              <>
                <MoneyDisplay amount={status.valueRequested} currency={workspace.currency} /> /{' '}
                <MoneyDisplay amount={status.valueTotal} currency={workspace.currency} />
              </>
            ),
            icon: Percent,
            tone: 'blue',
            title: t('rfq_workspace.kpi_coverage_hint', {
              defaultValue:
                'Value of everything requested, drafts on this page included, against the BOQ total. Deductions do not count.',
            }),
          },
          {
            key: 'added',
            label: t('rfq_workspace.kpi_added', { defaultValue: 'Added by these drafts' }),
            value: <MoneyDisplay amount={added} currency={workspace.currency} />,
            icon: Plus,
          },
          {
            key: 'open',
            label: t('rfq_workspace.kpi_open', { defaultValue: 'Positions still open' }),
            value: status.lines.open + status.lines.partial,
            sub: t('rfq_workspace.kpi_open_of', {
              defaultValue: 'Positions in total: {{number}}',
              number: status.lines.total,
            }),
            icon: CircleDashed,
          },
          {
            key: 'twice',
            label: t('rfq_workspace.requested_twice', { defaultValue: 'Requested twice' }),
            value: excessCount,
            icon: AlertTriangle,
            tone: excessCount > 0 ? 'warning' : 'default',
            tintValue: excessCount > 0,
          },
        ]}
      />
      <CreatedRequests created={created} />
      <BudgetSplitPanel boqId={boqId} />
      <DndContext
        sensors={sensors}
        collisionDetection={pointerWithin}
        autoScroll={{ canScroll: (element) => element.getAttribute('role') !== 'tree' }}
        onDragStart={onDragStart}
        onDragEnd={onDragEnd}
        onDragCancel={() => setDragging(null)}
      >
        <div className="grid min-w-0 grid-cols-1 items-start gap-4 md:grid-cols-2 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
          <Card className="min-w-0 space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <label className="relative min-w-0 flex-1">
                <Search
                  size={14}
                  aria-hidden
                  className="pointer-events-none absolute top-1/2 -translate-y-1/2 text-content-tertiary ltr:left-2.5 rtl:right-2.5"
                />
                <input
                  type="search"
                  className="oe-input ps-8"
                  value={search}
                  placeholder={t('rfq_bidding.boq_resources_search', { defaultValue: 'Search by name or code' })}
                  aria-label={t('rfq_bidding.boq_resources_search', { defaultValue: 'Search by name or code' })}
                  onChange={(e) => setSearch(e.target.value)}
                />
              </label>
              {sections.length > 0 && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setExpanded(allOpen ? new Set() : new Set([...expanded, ...sections]))}
                >
                  {allOpen
                    ? t('validation.collapse_all', { defaultValue: 'Collapse all' })
                    : t('validation.expand_all', { defaultValue: 'Expand all' })}
                </Button>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              {billKinds.length > 0 && (
                <div
                  role="group"
                  aria-label={t('rfq_bidding.boq_filter_label', { defaultValue: 'Resource category' })}
                >
                  <ChipBar
                    size="sm"
                    chips={billKinds.map((k) => ({ value: k, label: categoryLabel(k, t) }))}
                    selected={[...kinds]}
                    onToggle={(k) =>
                      setKinds((prev) => {
                        const next = new Set(prev);
                        if (!next.delete(k)) next.add(k);
                        return next;
                      })
                    }
                  />
                </div>
              )}
              <label className="flex items-center gap-1.5 text-xs text-content-secondary">
                <input type="checkbox" checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)} />
                {t('rfq_workspace.state_open', { defaultValue: 'Still open' })}
              </label>
            </div>
            {kinds.size > 0 && (
              <p className="text-xs text-content-tertiary">
                {t('rfq_workspace.kinds_note', {
                  defaultValue: 'Only the chosen categories are shown and added.',
                })}
              </p>
            )}
            {rows.length === 0 ? (
              <EmptyState
                icon={<Search size={20} />}
                title={t('boq.sheet.find_none', { defaultValue: 'No matches' })}
              />
            ) : (
              <BoqRequestTree
                rows={rows}
                status={status}
                drafted={drafted}
                requests={workspace.requests}
                selected={selected}
                current={current}
                targetName={mayCreate ? nameOf(active) : null}
                onCurrent={setCurrent}
                onToggleExpand={toggleExpand}
                onToggleSelect={toggleSelect}
                onAdd={(id) => add(withSelection(id), active.id)}
              />
            )}
            {mayCreate && (
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs text-content-tertiary" aria-live="polite">
                  {t('rfq_workspace.selected', { defaultValue: 'Selected: {{number}}', number: selected.size })}
                </span>
                <div className="flex min-w-0 flex-wrap gap-2">
                  {selected.size > 0 && (
                    <Button variant="ghost" size="sm" onClick={() => setSelected(new Set())}>
                      {t('common.clear_selection', { defaultValue: 'Clear selection' })}
                    </Button>
                  )}
                  <Button
                    variant="secondary"
                    size="sm"
                    icon={<Plus size={14} />}
                    disabled={selected.size === 0}
                    onClick={() => add([...selected], active.id)}
                  >
                    <span className="max-w-[16rem] truncate">
                      {t('rfq_workspace.add_to', { defaultValue: 'Add to {{name}}', name: nameOf(active) })}
                    </span>
                  </Button>
                </div>
              </div>
            )}
          </Card>

          {mayCreate ? (
            <div className="min-w-0 space-y-3">
              {drafts.map((draft) => (
                <RequestDraftCard
                  key={draft.id}
                  draft={draft}
                  name={nameOf(draft)}
                  index={index}
                  excess={excess}
                  kinds={allowed}
                  targets={targets.filter((x) => !drafts.some((d) => d.id !== draft.id && d.target?.id === x.id))}
                  isActive={draft.id === active.id}
                  activeName={nameOf(active)}
                  onActivate={() => setActiveId(draft.id)}
                  onChange={(next) => setDrafts((prev) => prev.map((d) => (d.id === next.id ? next : d)))}
                  onRemove={() => void removeDraft(draft)}
                  onMoveToActive={(key) => setDrafts((prev) => moveLine(prev, draft.id, key, active.id))}
                />
              ))}
              {drafts.length < MAX_DRAFTS && (
                <NewDraftZone
                  onClick={() => {
                    const fresh = newDraft(active.kind);
                    setDrafts([...drafts, fresh]);
                    setActiveId(fresh.id);
                  }}
                />
              )}
              <Card className="space-y-2">
                {excessCount > 0 && (
                  <label className="flex items-start gap-2 text-sm text-semantic-warning">
                    <input
                      type="checkbox"
                      className="mt-1"
                      checked={accepted}
                      onChange={(e) => setAccepted(e.target.checked)}
                    />
                    {t('rfq_workspace.accept_excess', {
                      defaultValue:
                        'More is requested than the BOQ contains. Request it anyway; this is recorded.',
                    })}
                  </label>
                )}
                {problem === 'title' && (
                  <p className="text-xs text-content-secondary">
                    {t('rfq_workspace.title_missing', { defaultValue: 'Give every request a title.' })}
                  </p>
                )}
                {save.isError && (
                  <p role="alert" className="text-sm text-semantic-error">
                    {saveError()}
                  </p>
                )}
                <Button
                  variant="primary"
                  icon={<Save size={16} />}
                  loading={save.isPending}
                  disabled={filled.length === 0 || problem !== null || (excessCount > 0 && !accepted)}
                  onClick={() => save.mutate()}
                >
                  {onlyNew
                    ? t('rfq_workspace.save_all', { defaultValue: 'Create all requests' })
                    : t('common.save', { defaultValue: 'Save' })}{' '}
                  ({filled.length})
                </Button>
                <p className="text-xs text-content-tertiary">
                  {t('rfq_workspace.save_note', {
                    defaultValue: 'Either all are created or none.',
                  })}
                </p>
              </Card>
            </div>
          ) : (
            <Card>
              <p className="text-sm text-content-secondary">
                {t('rfq_workspace.read_only', {
                  defaultValue: 'Creating requests needs the editor role.',
                })}
              </p>
            </Card>
          )}
        </div>
        <DragOverlay dropAnimation={null}>
          {dragging !== null && (
            <div className="max-w-xs truncate rounded-lg border border-oe-blue bg-surface-primary px-3 py-2 text-sm text-content-primary shadow-lg">
              {dragging}
            </div>
          )}
        </DragOverlay>
      </DndContext>
      <ConfirmDialog {...confirmProps} />
    </>
  );
}

function NewDraftZone({ onClick }: { onClick: () => void }) {
  const { t } = useTranslation();
  const { setNodeRef, isOver } = useDroppable({ id: NEW_DRAFT });
  return (
    <div
      ref={setNodeRef}
      data-testid="draft-new"
      className={clsx(
        'flex justify-center rounded-xl border border-dashed p-3',
        isOver ? 'border-oe-blue bg-oe-blue/10' : 'border-border',
      )}
    >
      <Button variant="ghost" size="sm" icon={<Plus size={14} />} onClick={onClick}>
        {t('rfq_workspace.new_draft', { defaultValue: 'New request' })}
      </Button>
    </div>
  );
}
