// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The scope list of a takeoff: everything the estimate must cover, who does it,
// and what nobody has measured yet. State and quantity are read from the
// measurement group of the item; a person only decides who does it.

import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, ClipboardCopy, ListChecks, Pencil, Plus, Trash2, X } from 'lucide-react';

import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  QuantityDisplay,
  Skeleton,
  WideModal,
  WideModalField,
  WideModalSection,
} from '@/shared/ui';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { getErrorMessage } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import { fmtList } from '@/shared/lib/formatters';

import {
  copyScopeExclusions,
  createScopeItem,
  deleteScopeItem,
  fetchScope,
  scopeKeys,
  searchScopeBoqLines,
  updateScopeItem,
  type ScopeFinding,
  type ScopeItem,
  type ScopeItemInput,
  type ScopeList,
  type ScopeResponsibility,
  type ScopeStatus,
} from '../scopeApi';

const STATUS_TONE: Record<ScopeStatus, 'neutral' | 'blue' | 'success' | 'warning'> = {
  pending: 'warning',
  unresolved: 'warning',
  measured: 'blue',
  reviewed: 'success',
  excluded: 'neutral',
};

const EMPTY: ScopeItemInput = {
  trade: '',
  zone: '',
  title: '',
  unit: '',
  responsibility: 'own',
  reason: '',
  package_id: null,
  measurement_group: '',
  boq_position_id: null,
};

function useScopeLabels() {
  const { t } = useTranslation();
  const by: Record<ScopeResponsibility, string> = {
    own: t('takeoff.scope.by_own', { defaultValue: 'Own work' }),
    subcontract: t('takeoff.scope.by_subcontract', { defaultValue: 'Subcontract' }),
    others: t('takeoff.scope.by_others', { defaultValue: 'Supplied by others' }),
    excluded: t('takeoff.scope.by_excluded', { defaultValue: 'Excluded' }),
    unresolved: t('takeoff.scope.by_unresolved', { defaultValue: 'Not decided' }),
  };
  const status: Record<ScopeStatus, string> = {
    pending: t('takeoff.scope.status_pending', { defaultValue: 'Not measured' }),
    measured: t('takeoff.scope.status_measured', { defaultValue: 'Measured' }),
    reviewed: t('takeoff.scope.status_reviewed', { defaultValue: 'Reviewed' }),
    excluded: by.excluded,
    unresolved: by.unresolved,
  };
  return { by, status };
}

export function ScopePanel({ projectId }: { projectId: string }) {
  const { t } = useTranslation();
  const { by, status } = useScopeLabels();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const { confirm, ...confirmProps } = useConfirm();
  const [openOnly, setOpenOnly] = useState(false);
  const [editing, setEditing] = useState<ScopeItem | 'new' | null>(null);

  // Measurements are drawn on the neighbouring tab, so the list is read again on every visit.
  const scopeQ = useQuery({
    queryKey: scopeKeys.list(projectId),
    queryFn: () => fetchScope(projectId),
    enabled: !!projectId,
    refetchOnMount: 'always',
  });
  const fail = (e: unknown) => addToast({ type: 'error', title: getErrorMessage(e) });
  const remove = useMutation({
    mutationFn: (id: string) => deleteScopeItem(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: scopeKeys.list(projectId) }),
    onError: fail,
  });
  const copy = useMutation({
    mutationFn: () => copyScopeExclusions(projectId),
    onSuccess: ({ copied }) =>
      addToast({ type: 'success', title: t('takeoff.scope.copied', { defaultValue: 'Exclusions copied: {{n}}', n: copied }) }),
    onError: fail,
  });

  if (!projectId) {
    return <EmptyState icon={<ListChecks size={24} />} title={t('takeoff.select_project_first', { defaultValue: 'Select a project first' })} />;
  }
  if (scopeQ.isError) {
    return <ErrorState title={getErrorMessage(scopeQ.error)} onRetry={() => void scopeQ.refetch()} />;
  }
  if (!scopeQ.data) return <Skeleton className="h-64 w-full" />;

  const { items, progress, findings, basis } = scopeQ.data;
  const shown = openOnly ? items.filter((i) => i.status === 'pending' || i.status === 'unresolved') : items;
  // A pending or undecided item already says so in its own row.
  const problems = findings.filter((f) => f.code !== 'pending' && f.code !== 'unresolved');
  const basisReason =
    basis === 'none'
      ? t('takeoff.scope.basis_none', { defaultValue: 'This project has no basis of estimate yet.' })
      : basis === 'final'
        ? t('takeoff.scope.basis_final', { defaultValue: 'The basis of estimate is final.' })
        : null;

  function sentence(f: ScopeFinding): string {
    if (f.code === 'unit_mismatch') {
      return t('takeoff.scope.finding_unit', {
        defaultValue: '{{title}}: listed in {{unit}}, measured in {{measured}}',
        title: f.params.title,
        unit: f.params.unit,
        measured: f.params.measured,
      });
    }
    return t('takeoff.scope.finding_priced', {
      defaultValue: '{{title}}: {{by}}, but BOQ line {{line}} carries a price',
      title: f.params.title,
      by: f.code === 'priced_but_excluded' ? by.excluded : by.others,
      line: f.params.line,
    });
  }

  async function askDelete(item: ScopeItem) {
    if (await confirm({ title: t('common.delete', { defaultValue: 'Delete' }), message: item.title })) remove.mutate(item.id);
  }

  const addButton = (
    <Button size="sm" variant="primary" icon={<Plus size={14} />} onClick={() => setEditing('new')} data-testid="scope-add">
      {t('plant.item.add_submit', { defaultValue: 'Add item' })}
    </Button>
  );

  return (
    <div className="space-y-4" data-testid="takeoff-scope">
      {items.length === 0 ? (
        <EmptyState
          icon={<ListChecks size={24} />}
          title={t('takeoff.scope.tab', { defaultValue: 'Scope list' })}
          description={t('takeoff.scope.empty_desc', {
            defaultValue: 'List everything the estimate must cover. The list then shows what is measured and what is still open.',
          })}
          action={addButton}
        />
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <div className="min-w-[16rem] flex-1">
              <p className="text-sm font-medium text-content-primary" data-testid="scope-progress">
                {t('takeoff.scope.progress', {
                  defaultValue: '{{done}} of {{total}} items measured ({{percent}} %)',
                  done: progress.done,
                  total: progress.in_scope,
                  percent: progress.percent,
                })}
              </p>
              <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-surface-tertiary" aria-hidden>
                <div className="h-full rounded-full bg-oe-blue" style={{ width: `${progress.percent}%` }} />
              </div>
            </div>
            <label className="flex items-center gap-2 text-sm text-content-secondary">
              <input type="checkbox" checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)} />
              {t('takeoff.scope.open_only', { defaultValue: 'Show open items only' })} ({progress.pending + progress.unresolved})
            </label>
            {progress.excluded > 0 ? (
              <Button
                size="sm"
                variant="secondary"
                icon={<ClipboardCopy size={14} />}
                loading={copy.isPending}
                disabledReason={basisReason}
                onClick={() => copy.mutate()}
                data-testid="scope-copy"
              >
                {t('takeoff.scope.copy', { defaultValue: 'Copy exclusions to the basis of estimate' })}
              </Button>
            ) : null}
            {addButton}
          </div>

          {problems.length > 0 ? (
            <ul className="space-y-1" data-testid="scope-findings">
              {problems.map((f) => (
                <li key={`${f.item_id}-${f.code}-${f.params.line ?? ''}`} className="flex items-start gap-2 text-sm text-content-primary">
                  <AlertTriangle
                    size={16}
                    className={f.severity === 'error' ? 'mt-0.5 shrink-0 text-semantic-error' : 'mt-0.5 shrink-0 text-semantic-warning'}
                    aria-hidden
                  />
                  {sentence(f)}
                </li>
              ))}
            </ul>
          ) : null}

          <Card padding="none">
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border-light text-xs text-content-tertiary">
                    <th className="px-3 py-2 text-start font-medium">{t('laborRates.trade', { defaultValue: 'Trade' })}</th>
                    <th className="px-3 py-2 text-start font-medium">{t('takeoff.scope.what', { defaultValue: 'What to measure' })}</th>
                    <th className="px-3 py-2 text-start font-medium">{t('takeoff.scope.by', { defaultValue: 'Done by' })}</th>
                    <th className="px-3 py-2 text-start font-medium">{t('takeoff.scope.group', { defaultValue: 'Measurement group' })}</th>
                    <th className="px-3 py-2 text-end font-medium">{t('common.quantity', { defaultValue: 'Quantity' })}</th>
                    <th className="px-3 py-2 text-start font-medium">{t('common.status', { defaultValue: 'Status' })}</th>
                    <th className="px-3 py-2" />
                  </tr>
                </thead>
                <tbody>
                  {shown.map((item) => (
                    <tr key={item.id} className="border-b border-border-light align-top last:border-0" data-testid={`scope-row-${item.id}`}>
                      <td className="px-3 py-2 text-content-secondary">{item.trade}</td>
                      <td className="px-3 py-2">
                        <div className="text-content-primary">{item.title}</div>
                        {item.zone ? <div className="text-xs text-content-tertiary">{item.zone}</div> : null}
                      </td>
                      <td className="px-3 py-2">
                        <div className="text-content-primary">{by[item.responsibility]}</div>
                        {item.reason ? <div className="text-xs text-content-tertiary">{item.reason}</div> : null}
                      </td>
                      <td className="px-3 py-2 text-content-secondary">
                        <div>{item.measurement_group}</div>
                        {item.boq_lines.length > 0 ? (
                          <div className="text-xs text-content-tertiary">
                            {t('certify.boq_line', { defaultValue: 'BOQ line' })}: {fmtList(item.boq_lines.map((l) => l.ordinal))}
                          </div>
                        ) : null}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 text-end tabular-nums">
                        {item.quantity === null ? (
                          <span className="text-content-tertiary">{item.unit}</span>
                        ) : (
                          <QuantityDisplay value={item.quantity} unit={item.unit} />
                        )}
                      </td>
                      <td className="px-3 py-2">
                        <Badge size="sm" variant={STATUS_TONE[item.status]}>{status[item.status]}</Badge>
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 text-end">
                        <Button
                          size="sm"
                          variant="ghost"
                          icon={<Pencil size={14} />}
                          aria-label={`${t('common.edit', { defaultValue: 'Edit' })}: ${item.title}`}
                          onClick={() => setEditing(item)}
                        />
                        <Button
                          size="sm"
                          variant="ghost"
                          icon={<Trash2 size={14} />}
                          aria-label={`${t('common.delete', { defaultValue: 'Delete' })}: ${item.title}`}
                          onClick={() => void askDelete(item)}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}
      {editing ? (
        <ScopeItemModal
          projectId={projectId}
          item={editing === 'new' ? null : editing}
          list={scopeQ.data}
          onClose={() => setEditing(null)}
        />
      ) : null}
      <ConfirmDialog {...confirmProps} />
    </div>
  );
}

function ScopeItemModal({ projectId, item, list, onClose }: { projectId: string; item: ScopeItem | null; list: ScopeList; onClose: () => void }) {
  const { t } = useTranslation();
  const { by } = useScopeLabels();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const chosen = item?.boq_lines.find((l) => l.position_id === item.boq_position_id);
  // A new item usually belongs to the trade of the one before it. A package or line deleted since is dropped.
  const [form, setForm] = useState<ScopeItemInput>(() =>
    item
      ? {
          trade: item.trade,
          zone: item.zone,
          title: item.title,
          unit: item.unit,
          responsibility: item.responsibility,
          reason: item.reason,
          package_id: list.packages.some((p) => p.id === item.package_id) ? item.package_id : null,
          measurement_group: item.measurement_group,
          boq_position_id: chosen ? chosen.position_id : null,
        }
      : { ...EMPTY, trade: list.items.at(-1)?.trade ?? '' },
  );
  const [line, setLine] = useState(chosen ? `${chosen.ordinal} ${chosen.description}` : '');
  const [query, setQuery] = useState('');
  const [q, setQ] = useState('');
  useEffect(() => {
    const timer = setTimeout(() => setQ(query.trim()), 250);
    return () => clearTimeout(timer);
  }, [query]);
  const linesQ = useQuery({
    queryKey: scopeKeys.boqLines(projectId, q),
    queryFn: () => searchScopeBoqLines(projectId, q),
    enabled: q.length > 0,
  });
  const save = useMutation({
    mutationFn: () => (item ? updateScopeItem(item.id, form) : createScopeItem(projectId, form)),
    onSuccess: (view) => {
      qc.setQueryData(scopeKeys.list(projectId), view);
      onClose();
    },
    onError: (e) => addToast({ type: 'error', title: getErrorMessage(e) }),
  });
  const set = <K extends keyof ScopeItemInput>(key: K, value: ScopeItemInput[K]) => setForm((f) => ({ ...f, [key]: value }));
  const reasonMissing = form.responsibility === 'excluded' && !form.reason.trim();
  const ready = form.title.trim() !== '' && form.unit.trim() !== '' && !reasonMissing;
  const trades = [...new Set(list.items.map((i) => i.trade).filter(Boolean))];

  return (
    <WideModal
      open
      onClose={onClose}
      size="md"
      busy={save.isPending}
      testId="scope-modal"
      title={item ? t('supplier_catalogs.edit_item', { defaultValue: 'Edit item' }) : t('plant.item.add_submit', { defaultValue: 'Add item' })}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={save.isPending}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button variant="primary" loading={save.isPending} disabled={!ready} onClick={() => save.mutate()} data-testid="scope-save">
            {t('common.save', { defaultValue: 'Save' })}
          </Button>
        </>
      }
    >
      <WideModalSection columns={2}>
        <WideModalField label={t('takeoff.scope.what', { defaultValue: 'What to measure' })} required span={2} htmlFor="scope-title">
          <input id="scope-title" className="oe-input w-full" maxLength={500} value={form.title} onChange={(e) => set('title', e.target.value)} />
        </WideModalField>
        <WideModalField label={t('laborRates.trade', { defaultValue: 'Trade' })} htmlFor="scope-trade">
          <input id="scope-trade" className="oe-input w-full" maxLength={120} list="scope-trades" value={form.trade} onChange={(e) => set('trade', e.target.value)} />
          <datalist id="scope-trades">{trades.map((x) => <option key={x} value={x} />)}</datalist>
        </WideModalField>
        <WideModalField label={t('locations.kind_zone', { defaultValue: 'Zone' })} htmlFor="scope-zone">
          <input id="scope-zone" className="oe-input w-full" maxLength={120} value={form.zone} onChange={(e) => set('zone', e.target.value)} />
        </WideModalField>
        <WideModalField
          label={t('takeoff.scope.group', { defaultValue: 'Measurement group' })}
          hint={t('takeoff.scope.group_hint', { defaultValue: 'The item counts as measured once a measurement is drawn in this group.' })}
          htmlFor="scope-group"
        >
          <input id="scope-group" className="oe-input w-full" maxLength={100} list="scope-groups" value={form.measurement_group} onChange={(e) => set('measurement_group', e.target.value)} />
          <datalist id="scope-groups">{list.groups.map((x) => <option key={x} value={x} />)}</datalist>
        </WideModalField>
        <WideModalField label={t('common.unit', { defaultValue: 'Unit' })} required htmlFor="scope-unit">
          <input id="scope-unit" className="oe-input w-full" maxLength={20} value={form.unit} onChange={(e) => set('unit', e.target.value)} />
        </WideModalField>
        <WideModalField label={t('takeoff.scope.by', { defaultValue: 'Done by' })} htmlFor="scope-by">
          <select id="scope-by" className="oe-input w-full" value={form.responsibility} onChange={(e) => set('responsibility', e.target.value as ScopeResponsibility)}>
            {(Object.keys(by) as ScopeResponsibility[]).map((x) => <option key={x} value={x}>{by[x]}</option>)}
          </select>
        </WideModalField>
        <WideModalField
          label={t('changeorders.reason', { defaultValue: 'Reason' })}
          required={form.responsibility === 'excluded'}
          error={reasonMissing ? t('takeoff.scope.reason_required', { defaultValue: 'Give a reason for the exclusion.' }) : undefined}
          htmlFor="scope-reason"
        >
          <input id="scope-reason" className="oe-input w-full" maxLength={1000} value={form.reason} onChange={(e) => set('reason', e.target.value)} />
        </WideModalField>
        {list.packages.length > 0 ? (
          <WideModalField label={t('plant.field.package', { defaultValue: 'Contract package' })} htmlFor="scope-package">
            <select id="scope-package" className="oe-input w-full" value={form.package_id ?? ''} onChange={(e) => set('package_id', e.target.value || null)}>
              <option value="" />
              {list.packages.map((p) => <option key={p.id} value={p.id}>{`${p.code} ${p.title}`.trim()}</option>)}
            </select>
          </WideModalField>
        ) : null}
        <WideModalField label={t('certify.boq_line', { defaultValue: 'BOQ line' })} span={2} htmlFor="scope-line">
          {form.boq_position_id ? (
            <div className="flex items-center gap-2 text-sm text-content-primary">
              <span className="min-w-0 flex-1 truncate" title={line}>{line}</span>
              <Button
                size="sm"
                variant="ghost"
                icon={<X size={14} />}
                aria-label={t('common.remove', { defaultValue: 'Remove' })}
                onClick={() => set('boq_position_id', null)}
              />
            </div>
          ) : (
            <>
              <input
                id="scope-line"
                className="oe-input w-full"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={t('common.search', { defaultValue: 'Search' })}
              />
              {q ? (
                <ul className="mt-1 max-h-40 overflow-y-auto rounded-lg border border-border-light">
                  {(linesQ.data?.items ?? []).map((l) => (
                    <li key={l.position_id}>
                      <button
                        type="button"
                        className="flex w-full gap-2 px-2 py-1 text-start text-sm hover:bg-surface-secondary"
                        onClick={() => {
                          set('boq_position_id', l.position_id);
                          setLine(`${l.ordinal} ${l.description}`);
                          setQuery('');
                        }}
                      >
                        <span className="font-medium tabular-nums">{l.ordinal}</span>
                        <span className="min-w-0 flex-1 truncate" title={l.description}>{l.description}</span>
                      </button>
                    </li>
                  ))}
                  {linesQ.isError ? <li className="px-2 py-1 text-sm text-semantic-error">{getErrorMessage(linesQ.error)}</li> : null}
                  {linesQ.data?.truncated ? (
                    <li className="px-2 py-1 text-sm text-content-tertiary">
                      {t('requirementSpec.boq.truncated', { defaultValue: 'Only the first 50 items are shown. Type more to narrow the search.' })}
                    </li>
                  ) : null}
                  {linesQ.isSuccess && linesQ.data.items.length === 0 ? (
                    <li className="px-2 py-1 text-sm text-content-tertiary">{t('boq.no_items_found', { defaultValue: 'No matching items found' })}</li>
                  ) : null}
                </ul>
              ) : null}
            </>
          )}
        </WideModalField>
      </WideModalSection>
    </WideModal>
  );
}
