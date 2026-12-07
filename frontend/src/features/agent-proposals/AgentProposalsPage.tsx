// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Agent proposals: everything an external AI agent wants to write, waiting for a person.
 *
 * Flow: scan the list (grouped project -> run), open one to see the diff, the
 * agent's rationale, the numbers it could and could not trace, and the sources
 * with a jump to the sheet or BOQ row; approve or reject one, or tick several
 * and decide at once. Approving a proposal that carries an unsourced number asks
 * first. Every applied change offers Undo.
 *
 * Keys (list focused): J/K or arrows move, X ticks, A approves, R rejects,
 * Enter opens, Esc closes the detail on narrow screens.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useQueryClient } from '@tanstack/react-query';
import clsx from 'clsx';
import { Bot, Check, RefreshCw, X } from 'lucide-react';
import {
  ActionButton,
  ActionConfirmDialog,
  describeRequestError,
  performActionOp,
  useApplyChatActionsBatch,
  useRejectChatActionsBatch,
  type ChatAction,
} from '@/features/erp-chat/actions';
import { applyChatAction, rejectChatAction, revertChatAction } from '@/features/erp-chat/actions/api';
import { toActionRequestError } from '@/features/erp-chat/actions/actionErrors';
import '@/features/erp-chat/actions/actions.css';
import { useToastStore } from '@/stores/useToastStore';
import { EmptyState } from '@/shared/ui/EmptyState';
import { ErrorState } from '@/shared/ui/ErrorState';
import { Skeleton } from '@/shared/ui/Skeleton';
import {
  PROPOSAL_TABS,
  flattenGroups,
  groupProposals,
  isApprovable,
  planSelection,
  projectOptions,
  pruneSelection,
  selectAllWaiting,
  selectOnlyVerified,
  stepId,
  tabCount,
  toggleId,
  type ProposalTab,
} from './helpers';
import { ProposalDetail } from './ProposalDetail';
import { ProposalRow } from './ProposalRow';
import { useAgentProposals } from './useAgentProposals';

const TAB_LABEL: Record<ProposalTab, [string, string]> = {
  waiting: ['agent_proposals.tab.waiting', 'Waiting'],
  applied: ['agent_proposals.tab.applied', 'Applied'],
  rejected: ['agent_proposals.tab.rejected', 'Rejected'],
  all: ['agent_proposals.tab.all', 'All'],
};

type Confirm = { kind: 'approve'; ids: string[]; flagged: number } | { kind: 'reject'; ids: string[] } | null;

export default function AgentProposalsPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const toast = useToastStore((s) => s.addToast);
  const [tab, setTab] = useState<ProposalTab>('waiting');
  const [projectId, setProjectId] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [activeId, setActiveId] = useState<string | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [confirm, setConfirm] = useState<Confirm>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const batchApply = useApplyChatActionsBatch();
  const batchReject = useRejectChatActionsBatch();

  const view = useAgentProposals(tab, true);
  const all = view.items;
  const projects = useMemo(() => projectOptions(all), [all]);
  const items = useMemo(() => (projectId ? all.filter((a) => a.project_id === projectId) : all), [all, projectId]);
  const groups = useMemo(() => groupProposals(items), [items]);
  const order = useMemo(() => flattenGroups(groups), [groups]);
  const byId = useMemo(() => new Map(items.map((a) => [a.id, a])), [items]);
  const active = activeId ? (byId.get(activeId) ?? null) : null;

  // A decided or vanished proposal leaves the selection; the open one falls back to the first row.
  useEffect(() => setSelected((s) => pruneSelection(s, items)), [items]);
  useEffect(() => {
    if (activeId && !byId.has(activeId)) setActiveId(null);
  }, [byId, activeId]);
  useEffect(() => {
    if (!activeId && order.length > 0 && typeof window !== 'undefined' && window.matchMedia?.('(min-width: 1024px)').matches) {
      setActiveId(order[0] ?? null);
    }
  }, [activeId, order]);

  const plan = useMemo(() => planSelection(selected, items), [selected, items]);

  const undoOne = useCallback(
    async (a: ChatAction) => {
      try {
        await performActionOp(qc, a.id, 'revert', () => revertChatAction(a.id));
      } catch {
        /* the row shows the refusal */
      }
    },
    [qc],
  );

  const offerUndo = useCallback(
    (done: ChatAction[], title: string) => {
      const undoable = done.filter((a) => a.status === 'applied' && a.can_revert);
      toast({
        type: 'success',
        title,
        ...(undoable.length > 0
          ? {
              action: {
                label: String(t('agent_proposals.undo', { defaultValue: 'Undo' })),
                onClick: () => void (async () => { for (const a of undoable) await undoOne(a); })(),
              },
            }
          : {}),
      }, { duration: 10000 });
    },
    [toast, t, undoOne],
  );

  const approveOne = useCallback(
    async (a: ChatAction) => {
      try {
        const res = await performActionOp(qc, a.id, 'apply', () => applyChatAction(a.id));
        if (res) offerUndo([res], String(t('agent_proposals.toast.approved', { defaultValue: 'Change applied' })));
      } catch {
        /* shown on the detail */
      }
    },
    [qc, offerUndo, t],
  );

  const rejectOne = useCallback(
    async (a: ChatAction) => {
      try {
        await performActionOp(qc, a.id, 'reject', () => rejectChatAction(a.id));
        toast({ type: 'info', title: String(t('agent_proposals.toast.rejected', { defaultValue: 'Proposal rejected' })) });
      } catch {
        /* shown on the detail */
      }
    },
    [qc, toast, t],
  );

  const requestApprove = useCallback(
    (a: ChatAction) => {
      if (!isApprovable(a)) return;
      const flagged = planSelection(new Set([a.id]), [a]).flagged.length;
      if (flagged > 0) setConfirm({ kind: 'approve', ids: [a.id], flagged });
      else void approveOne(a);
    },
    [approveOne],
  );

  const runBatchApprove = useCallback(
    async (ids: string[]) => {
      try {
        const done = await batchApply.mutateAsync(ids);
        const ok = done.filter((a) => a.status === 'applied');
        offerUndo(ok, String(t('agent_proposals.toast.approved_n', { defaultValue: '{{count}} changes applied', count: ok.length })));
        if (ok.length < ids.length) {
          toast({ type: 'warning', title: String(t('agent_proposals.toast.some_failed', { defaultValue: '{{count}} could not be applied', count: ids.length - ok.length })) });
        }
        setSelected(new Set());
      } catch (err) {
        toast({ type: 'error', title: describeRequestError(toActionRequestError(err, 'apply'), t) });
      }
    },
    [batchApply, offerUndo, toast, t],
  );

  const runBatchReject = useCallback(
    async (ids: string[]) => {
      try {
        const done = await batchReject.mutateAsync({ ids });
        toast({ type: 'info', title: String(t('agent_proposals.toast.rejected_n', { defaultValue: '{{count}} proposals rejected', count: done.length })) });
        setSelected(new Set());
      } catch (err) {
        toast({ type: 'error', title: describeRequestError(toActionRequestError(err, 'reject'), t) });
      }
    },
    [batchReject, toast, t],
  );

  const batchBusy = batchApply.isPending || batchReject.isPending;

  const focusRow = (id: string | null) => {
    if (!id) return;
    setActiveId(id);
    listRef.current?.querySelector<HTMLElement>(`[data-row-button][data-action-id="${CSS.escape(id)}"]`)?.focus();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const el = e.target as HTMLElement;
    if (el.closest('input,textarea,select') && el.getAttribute('type') !== 'checkbox') return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const cur = el.closest<HTMLElement>('[data-action-id]')?.dataset.actionId ?? activeId;
    const act = cur ? byId.get(cur) : undefined;
    switch (e.key) {
      case 'j':
      case 'ArrowDown':
        e.preventDefault();
        focusRow(stepId(order, cur ?? null, 1));
        break;
      case 'k':
      case 'ArrowUp':
        e.preventDefault();
        focusRow(stepId(order, cur ?? null, -1));
        break;
      case 'x':
        if (act && act.status === 'proposed') {
          e.preventDefault();
          setSelected((s) => toggleId(s, act.id));
        }
        break;
      case 'a':
        if (act) {
          e.preventDefault();
          requestApprove(act);
        }
        break;
      case 'r':
        if (act?.can_reject && act.status === 'proposed') {
          e.preventDefault();
          void rejectOne(act);
        }
        break;
      case 'Enter':
        if (act && el.matches('[data-row-button]')) setDetailOpen(true);
        break;
      case 'Escape':
        setDetailOpen(false);
        break;
      default:
    }
  };

  const counts = view.counts;
  const waitingTotal = counts ? counts.proposed + counts.failed : 0;
  const approvableAll = selectAllWaiting(items, projectId);
  const verifiedOnly = selectOnlyVerified(items);

  return (
    <div className="oe-act mx-auto flex h-full min-h-0 w-full max-w-[1480px] flex-col gap-4 px-4 py-6 text-[var(--act-text)] sm:px-6" data-testid="agent-proposals-page">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-2xl font-semibold tracking-tight">{t('agent_proposals.title', { defaultValue: 'Agent proposals' })}</h1>
          <p className="mt-1 max-w-2xl text-sm text-[var(--act-text-2)]">
            {t('agent_proposals.intro', {
              defaultValue: 'External AI agents never write to your project directly. What they want to change waits here, with the sources they relied on, until you approve it.',
            })}
          </p>
        </div>
        <ActionButton tone="ghost" icon={<RefreshCw size={14} />} busy={view.isFetching && !view.isLoading} busyLabel={String(t('agent_proposals.refreshing', { defaultValue: 'Refreshing…' }))} onClick={view.refetch}>
          {t('agent_proposals.refresh', { defaultValue: 'Refresh' })}
        </ActionButton>
      </header>

      <div className="flex flex-wrap items-center gap-3">
        <div role="tablist" aria-label={String(t('agent_proposals.tabs', { defaultValue: 'Proposal status' }))} className="inline-flex rounded-lg border border-[var(--act-border)] p-0.5">
          {PROPOSAL_TABS.map((k) => {
            const on = tab === k;
            const n = counts ? tabCount(k, counts) : null;
            return (
              <button
                key={k}
                role="tab"
                type="button"
                aria-selected={on}
                onClick={() => { setTab(k); setSelected(new Set()); }}
                data-testid={`tab-${k}`}
                className={clsx(
                  'rounded-md px-3 py-1.5 text-xs font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--act-accent)]',
                  on ? 'bg-[var(--act-accent-subtle)] text-[var(--act-accent)]' : 'text-[var(--act-text-2)] hover:text-[var(--act-text)]',
                )}
              >
                {t(TAB_LABEL[k][0], { defaultValue: TAB_LABEL[k][1] })}
                {n !== null ? <span className="ms-1.5 tabular-nums text-[var(--act-text-3)]">{n}</span> : null}
              </button>
            );
          })}
        </div>
        {projects.length > 1 ? (
          <select
            value={projectId ?? ''}
            onChange={(e) => setProjectId(e.target.value || null)}
            aria-label={String(t('agent_proposals.project_filter', { defaultValue: 'Project' }))}
            className="h-8 rounded-md border border-[var(--act-border)] bg-[var(--act-bg)] px-2 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--act-accent)]"
          >
            <option value="">{t('agent_proposals.all_projects', { defaultValue: 'All projects' })}</option>
            {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        ) : null}
        {tab === 'waiting' && approvableAll.length > 0 ? (
          <div className="ms-auto flex items-center gap-1 text-xs">
            <button type="button" className="rounded-md px-2 py-1 text-[var(--act-accent)] hover:bg-[var(--act-accent-subtle)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--act-accent)]" onClick={() => setSelected(new Set(approvableAll))} data-testid="select-all">
              {t('agent_proposals.select_all', { defaultValue: 'Select all ({{count}})', count: approvableAll.length })}
            </button>
            {verifiedOnly.length > 0 ? (
              <button type="button" className="rounded-md px-2 py-1 text-[var(--act-accent)] hover:bg-[var(--act-accent-subtle)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--act-accent)]" onClick={() => setSelected(new Set(verifiedOnly))} data-testid="select-verified">
                {t('agent_proposals.select_verified', { defaultValue: 'Only fully sourced ({{count}})', count: verifiedOnly.length })}
              </button>
            ) : null}
          </div>
        ) : null}
      </div>

      <div className="grid min-h-0 flex-1 gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)]">
        <div className={clsx('flex min-h-0 flex-col', detailOpen && 'hidden lg:flex')}>
          {view.isLoading ? (
            <div className="space-y-2" data-testid="proposals-loading" aria-busy="true">
              {[0, 1, 2, 3].map((i) => <Skeleton key={i} height={64} className="w-full" />)}
            </div>
          ) : view.isError ? (
            <ErrorState
              title={String(t('agent_proposals.error', { defaultValue: 'The proposals could not be loaded' }))}
              hint={String(t('agent_proposals.error_hint', { defaultValue: 'Check your connection and try again.' }))}
              onRetry={view.refetch}
            />
          ) : items.length === 0 ? (
            <EmptyState
              icon={<Bot size={28} />}
              title={tab === 'waiting'
                ? String(t('agent_proposals.empty.waiting', { defaultValue: 'Nothing is waiting for review' }))
                : String(t('agent_proposals.empty.other', { defaultValue: 'No proposals here yet' }))}
              description={String(t('agent_proposals.empty.body', { defaultValue: 'When a connected agent proposes a measurement or a BOQ change, it shows up here first.' }))}
            />
          ) : (
            <div ref={listRef} onKeyDown={onKeyDown} className="min-h-0 flex-1 space-y-5 overflow-y-auto pb-24 pe-1" data-testid="proposal-list">
              {groups.map((g) => (
                <section key={g.projectId ?? 'none'} aria-label={g.projectName ?? undefined} className="space-y-2">
                  {g.projectName ? <h2 className="px-1 text-xs font-semibold text-[var(--act-text-2)]">{g.projectName}</h2> : null}
                  {g.batches.map((b) => (
                    <ul key={b.batchId ?? 'loose'} className="space-y-0.5" aria-label={String(t('agent_proposals.run', { defaultValue: 'Agent run' }))}>
                      {b.items.map((a) => (
                        <ProposalRow
                          key={a.id}
                          action={a}
                          active={a.id === activeId}
                          selected={selected.has(a.id)}
                          onSelect={(id) => { setActiveId(id); setDetailOpen(true); }}
                          onToggle={(id) => setSelected((s) => toggleId(s, id))}
                        />
                      ))}
                    </ul>
                  ))}
                </section>
              ))}
              {view.total > items.length ? (
                <p className="px-1 text-xs text-[var(--act-text-3)]">
                  {t('agent_proposals.more', { defaultValue: 'Showing the newest {{shown}} of {{total}}.', shown: items.length, total: view.total })}
                </p>
              ) : null}
            </div>
          )}
        </div>

        <div className={clsx('min-h-0 rounded-xl border border-[var(--act-border)] bg-[var(--act-bg)] p-5', !detailOpen && 'hidden lg:block')}>
          {active ? (
            <ProposalDetail
              action={active}
              onApprove={requestApprove}
              onReject={(a) => void rejectOne(a)}
              onUndo={(a) => void undoOne(a)}
              onBack={() => setDetailOpen(false)}
            />
          ) : (
            <p className="flex h-full min-h-40 items-center justify-center text-sm text-[var(--act-text-3)]">
              {t('agent_proposals.pick', { defaultValue: 'Pick a proposal to see what it changes.' })}
            </p>
          )}
        </div>
      </div>

      {selected.size > 0 ? (
        <div
          role="region"
          aria-label={String(t('agent_proposals.batch', { defaultValue: 'Decide on the selection' }))}
          className="fixed inset-x-4 bottom-4 z-30 mx-auto flex max-w-2xl flex-wrap items-center gap-2 rounded-xl border border-[var(--act-border)] bg-[var(--act-bg)] px-4 py-3 shadow-lg motion-safe:animate-fade-in"
          data-testid="batch-bar"
        >
          <span className="me-auto text-sm font-medium tabular-nums">
            {t('agent_proposals.selected', { defaultValue: '{{count}} selected', count: selected.size })}
            {plan.flagged.length > 0 ? (
              <span className="ms-2 text-xs font-normal text-[var(--act-warning)]">
                {t('agent_proposals.selected_flagged', { defaultValue: '{{count}} with an unsourced number', count: plan.flagged.length })}
              </span>
            ) : null}
          </span>
          <ActionButton tone="ghost" onClick={() => setSelected(new Set())}>{t('agent_proposals.clear', { defaultValue: 'Clear' })}</ActionButton>
          <ActionButton tone="secondary" icon={<X size={14} />} busy={batchReject.isPending} disabled={batchBusy || plan.reject.length === 0} onClick={() => setConfirm({ kind: 'reject', ids: plan.reject })} data-testid="batch-reject">
            {t('agent_proposals.reject_n', { defaultValue: 'Reject {{count}}', count: plan.reject.length })}
          </ActionButton>
          <ActionButton
            tone="primary"
            icon={<Check size={14} />}
            busy={batchApply.isPending}
            disabled={batchBusy || plan.approve.length === 0}
            onClick={() => (plan.flagged.length > 0 ? setConfirm({ kind: 'approve', ids: plan.approve, flagged: plan.flagged.length }) : void runBatchApprove(plan.approve))}
            data-testid="batch-approve"
          >
            {t('agent_proposals.approve_n', { defaultValue: 'Approve {{count}}', count: plan.approve.length })}
          </ActionButton>
        </div>
      ) : null}

      <ActionConfirmDialog
        open={confirm !== null}
        title={String(confirm?.kind === 'reject'
          ? t('agent_proposals.confirm.reject_title', { defaultValue: 'Reject {{count}} proposals?', count: confirm.ids.length })
          : t('agent_proposals.confirm.approve_title', { defaultValue: 'Approve with unsourced numbers?' }))}
        message={String(confirm?.kind === 'reject'
          ? t('agent_proposals.confirm.reject_body', { defaultValue: 'The agent is told they were rejected. Nothing is written to the project.' })
          : t('agent_proposals.confirm.approve_body', {
              defaultValue: '{{count}} of the selected proposals contain a number no cited source supports. Approving writes them to the project as they are.',
              count: confirm?.kind === 'approve' ? confirm.flagged : 0,
            }))}
        confirmLabel={String(confirm?.kind === 'reject' ? t('agent_proposals.reject', { defaultValue: 'Reject' }) : t('agent_proposals.approve_anyway', { defaultValue: 'Approve anyway' }))}
        cancelLabel={String(t('common.cancel', { defaultValue: 'Cancel' }))}
        onCancel={() => setConfirm(null)}
        onConfirm={() => {
          const c = confirm;
          setConfirm(null);
          if (!c) return;
          if (c.kind === 'reject') void runBatchReject(c.ids);
          else if (c.ids.length === 1 && byId.get(c.ids[0]!)) void approveOne(byId.get(c.ids[0]!)!);
          else void runBatchApprove(c.ids);
        }}
      />
    </div>
  );
}
