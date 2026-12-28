// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Local charges: levies, licence taxes and permit fees set by a municipality or
 * region. One tab calculates them for a site and a date, the other keeps the
 * rules with source, dates, versions and review. The platform ships no rate.
 */

import { useDeferredValue, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Landmark, Plus } from 'lucide-react';
import {
  Badge,
  Breadcrumb,
  Button,
  Card,
  ConfirmDialog,
  DateDisplay,
  DismissibleInfo,
  EmptyState,
  ErrorState,
  SkeletonText,
  TabBar,
  WideModal,
  WideModalField,
} from '@/shared/ui';
import { PageHeader } from '@/shared/ui/PageHeader';
import { getErrorMessage } from '@/shared/lib/api';
import { projectsApi } from '@/features/projects/api';
import { useActiveProjectId } from '@/shared/hooks/useActiveProjectId';
import { useAuthStore } from '@/stores/useAuthStore';
import { useToastStore } from '@/stores/useToastStore';
import { localChargesApi, type Charge, type Place, type Rule } from './api';
import { CalculatorPanel } from './CalculatorPanel';
import { ChargeDialog } from './ChargeDialog';
import { baseLabel, issueLabel, methodLabel, stateLabel } from './labels';
import { BLOCKING_ISSUES, STATE_VARIANT, trimDecimal } from './logic';
import { fmtList } from '@/shared/lib/formatters';

const WRITER_ROLES = new Set(['admin', 'manager', 'editor']);
const REVIEWER_ROLES = new Set(['admin', 'manager']);

function RuleFigures({ rule }: { rule: Rule }) {
  const { t } = useTranslation();
  const rates = rule.method === 'flat' ? [rule.rate_pct] : rule.brackets.map((b) => b.rate_pct);
  const shown = rates.filter(Boolean).map((r) => `${trimDecimal(r)} %`).join(' / ');
  return (
    <>
      <span dir="ltr" className="tabular-nums">{rule.method === 'fixed' ? `${trimDecimal(rule.fixed_amount)} ${rule.currency}` : shown}</span>
      <span className="block text-xs text-content-tertiary">{methodLabel(t, rule.method)}{rule.method !== 'fixed' && `, ${baseLabel(t, rule.base)}`}</span>
    </>
  );
}

interface RuleActions {
  canWrite: boolean;
  canReview: boolean;
  userId: string | null;
  onChange: (rule: Rule) => void;
  onReview: (rule: Rule) => void;
  onWithdraw: (rule: Rule) => void;
}

function VersionRow({ rule, newest, actions }: { rule: Rule; newest: boolean; actions: RuleActions }) {
  const { t } = useTranslation();
  const blocked = rule.issues.some((id) => BLOCKING_ISSUES.has(id));
  const issues = rule.issues.map((id) => issueLabel(t, id)).filter((text): text is string => Boolean(text));
  const own = rule.entered_by !== null && rule.entered_by === actions.userId;
  const ownText = t('local_charges.self_review', { defaultValue: 'You entered this version, so a second person has to review it. If you work alone, create a second account with the manager role in the user management and let that person compare the rule with its source.' });
  const live = rule.state !== 'withdrawn' && rule.state !== 'replaced';
  return (
    <tr className="align-top">
      <td className="tabular-nums">v{rule.version}</td>
      <td>
        <Badge variant={STATE_VARIANT[rule.state]} size="sm">{stateLabel(t, rule.state)}</Badge>
        {issues.map((text) => <span key={text} className="mt-1 block text-xs text-semantic-warning">{text}</span>)}
        {rule.withdrawn_reason && <span className="mt-1 block text-xs text-content-tertiary">{rule.withdrawn_reason}</span>}
      </td>
      <td><RuleFigures rule={rule} /></td>
      <td className="whitespace-nowrap">
        <DateDisplay value={rule.valid_from} />{' - '}{rule.valid_until && <DateDisplay value={rule.valid_until} />}
      </td>
      <td>
        {/^https?:\/\//i.test(rule.source_url) ? (
          <a href={rule.source_url} target="_blank" rel="noopener noreferrer" className="text-oe-blue-text hover:underline">{rule.source_title || rule.source_url}</a>
        ) : (
          rule.source_title
        )}
        {rule.source_article && <span className="block text-xs text-content-tertiary">{rule.source_article}</span>}
        <span className="block text-xs text-content-tertiary">
          {t('local_charges.entered_by', { defaultValue: 'Entered by' })}: {rule.entered_by_name ?? '-'}, <DateDisplay value={rule.created_at} />
        </span>
        {rule.reviewed_at && (
          <span className="block text-xs text-content-tertiary">
            {t('local_charges.reviewed_by', { defaultValue: 'Reviewed by' })}: {rule.reviewed_by_name ?? '-'}, <DateDisplay value={rule.reviewed_at} />
          </span>
        )}
      </td>
      <td>
        <span className="flex flex-wrap justify-end gap-2">
          {actions.canReview && rule.state === 'unreviewed' && (
            <Button variant="primary" size="sm" disabled={blocked || own} title={blocked ? fmtList(issues) : own ? ownText : undefined} onClick={() => actions.onReview(rule)}>
              {t('local_charges.review', { defaultValue: 'Mark as reviewed' })}
            </Button>
          )}
          {actions.canWrite && newest && (
            <Button variant="secondary" size="sm" onClick={() => actions.onChange(rule)}>{t('local_charges.new_version', { defaultValue: 'New version' })}</Button>
          )}
          {actions.canReview && live && (
            <Button variant="ghost" size="sm" onClick={() => actions.onWithdraw(rule)}>{t('local_charges.withdraw', { defaultValue: 'Withdraw' })}</Button>
          )}
        </span>
        {actions.canReview && own && rule.state === 'unreviewed' && <span className="mt-1 block max-w-xs text-xs text-content-secondary">{ownText}</span>}
      </td>
    </tr>
  );
}

function ChargeCard({ charge, actions }: { charge: Charge; actions: RuleActions }) {
  const { t } = useTranslation();
  const [all, setAll] = useState(false);
  const { current, versions } = charge;
  // A version waiting for review must not hide behind the history button.
  const shown = all ? versions : versions.filter((v) => v.id === current.id || v.state === 'unreviewed' || v.state === 'upcoming');
  const newest = versions.find((v) => v.state !== 'withdrawn') ?? versions[0];
  return (
    <Card className="p-4">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <h2 className="oe-card-title">
          {current.charge_name}{' '}
          <span className="font-normal text-content-secondary">{fmtList([current.municipality, current.region, current.country].filter(Boolean))}</span>
        </h2>
        {versions.length > 1 && (
          <Button variant="ghost" size="sm" aria-expanded={all} onClick={() => setAll((v) => !v)}>
            {t('local_charges.versions', { defaultValue: 'Versions' })} ({versions.length})
          </Button>
        )}
      </div>
      <div className="overflow-x-auto">
        <table className="oe-table w-full">
          <tbody>{shown.map((v) => <VersionRow key={v.id} rule={v} newest={v.id === newest?.id} actions={actions} />)}</tbody>
        </table>
      </div>
    </Card>
  );
}

function WithdrawDialog({ rule, onClose, onDone }: { rule: Rule; onClose: () => void; onDone: () => void }) {
  const { t } = useTranslation();
  const [reason, setReason] = useState('');
  const withdrawM = useMutation({ mutationFn: () => localChargesApi.withdraw(rule.id, reason.trim()), onSuccess: onDone });
  return (
    <WideModal
      open
      size="sm"
      onClose={onClose}
      busy={withdrawM.isPending}
      title={t('local_charges.withdraw', { defaultValue: 'Withdraw' })}
      subtitle={`${rule.charge_name}, v${rule.version}`}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t('common.cancel', { defaultValue: 'Cancel' })}</Button>
          <Button variant="danger" disabled={reason.trim().length < 3 || withdrawM.isPending} onClick={() => withdrawM.mutate()}>{t('local_charges.withdraw', { defaultValue: 'Withdraw' })}</Button>
        </>
      }
    >
      <WideModalField label={t('local_charges.reason', { defaultValue: 'Reason' })} required error={withdrawM.isError ? getErrorMessage(withdrawM.error) : undefined}>
        <textarea className="oe-textarea" rows={3} maxLength={2000} value={reason} onChange={(e) => setReason(e.target.value)} />
      </WideModalField>
    </WideModal>
  );
}

export function LocalChargesPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const role = useAuthStore((s) => s.userRole) ?? '';
  const userId = useAuthStore((s) => s.userId);
  const projectId = useActiveProjectId();
  const [tab, setTab] = useState<'calculate' | 'rules'>('calculate');
  const [search, setSearch] = useState('');
  const [editing, setEditing] = useState<{ rule: Rule | null } | null>(null);
  const [reviewing, setReviewing] = useState<Rule | null>(null);
  const [withdrawing, setWithdrawing] = useState<Rule | null>(null);
  const needle = useDeferredValue(search.trim());

  const allQ = useQuery({ queryKey: ['local-charges', 'list', ''], queryFn: () => localChargesApi.list('') });
  const foundQ = useQuery({ queryKey: ['local-charges', 'list', needle], queryFn: () => localChargesApi.list(needle), enabled: tab === 'rules' });
  const projectQ = useQuery({ queryKey: ['local-charges', 'project', projectId], queryFn: () => projectsApi.get(projectId), enabled: !!projectId });

  const place: Place = { country: projectQ.data?.country_code ?? '', region: '', municipality: '' };
  const currency = projectQ.data?.currency ?? '';
  const charges = allQ.data?.items ?? [];
  const canWrite = WRITER_ROLES.has(role);
  const refresh = () => void qc.invalidateQueries({ queryKey: ['local-charges'] });
  const reviewM = useMutation({
    mutationFn: (rule: Rule) => localChargesApi.review(rule.id),
    onSuccess: refresh,
    onError: (e) => addToast({ type: 'error', title: getErrorMessage(e) }),
    onSettled: () => setReviewing(null),
  });
  const actions: RuleActions = {
    canWrite,
    canReview: REVIEWER_ROLES.has(role),
    userId,
    onChange: (rule) => setEditing({ rule }),
    onReview: setReviewing,
    onWithdraw: setWithdrawing,
  };
  const addButton = canWrite ? (
    <Button variant="primary" icon={<Plus size={16} />} onClick={() => setEditing({ rule: null })}>{t('local_charges.add', { defaultValue: 'Add charge' })}</Button>
  ) : undefined;
  const waiting = allQ.isLoading || (!!projectId && projectQ.isLoading);

  return (
    <div className="space-y-5 animate-fade-in">
      <Breadcrumb items={[{ label: t('local_charges.title', { defaultValue: 'Local charges' }) }]} />
      <PageHeader
        srTitle={t('local_charges.title', { defaultValue: 'Local charges' })}
        subtitle={t('sidebar.help.local_charges', { defaultValue: 'Levies and permit fees by place and date, with source and review.' })}
        actions={addButton}
      />
      <DismissibleInfo storageKey="local_charges" title={t('local_charges.intro_title', { defaultValue: 'How local charges work' })}>
        {t('local_charges.intro_body', { defaultValue: 'Enter each charge from its ordinance or fee schedule. A manager compares it with the source. For a place and a date you then see every charge and how it was calculated. A rule that is missing, not reviewed or entered twice is shown, but never added to the total.' })}
      </DismissibleInfo>

      {waiting ? (
        <Card className="p-4"><SkeletonText lines={6} /></Card>
      ) : allQ.isError ? (
        <ErrorState title={t('local_charges.load_error', { defaultValue: 'Local charges could not be loaded' })} hint={getErrorMessage(allQ.error)} onRetry={() => void allQ.refetch()} />
      ) : charges.length === 0 ? (
        <EmptyState
          icon={<Landmark size={28} />}
          title={t('local_charges.empty_title', { defaultValue: 'No local charges yet' })}
          description={t('local_charges.empty_body', { defaultValue: 'The platform ships no rates, because they change by local decision. Enter the first charge with its source.' })}
          action={addButton}
        />
      ) : (
        <>
          <TabBar
            tabs={[
              { id: 'calculate' as const, label: t('local_charges.tab_calculate', { defaultValue: 'Calculate' }) },
              { id: 'rules' as const, label: t('local_charges.title', { defaultValue: 'Local charges' }), badge: allQ.data?.total },
            ]}
            activeId={tab}
            onChange={setTab}
            ariaLabel={t('local_charges.title', { defaultValue: 'Local charges' })}
          />
          {tab === 'calculate' ? (
            <CalculatorPanel key={projectId} charges={charges} projectId={projectId} initialPlace={place} initialCurrency={currency} canWrite={canWrite} />
          ) : (
            <div className="space-y-3">
              <input
                type="search"
                className="oe-input w-full sm:w-72"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder={t('common.search', { defaultValue: 'Search' })}
                aria-label={t('common.search', { defaultValue: 'Search' })}
              />
              {foundQ.isError ? (
                <ErrorState title={t('local_charges.load_error', { defaultValue: 'Local charges could not be loaded' })} hint={getErrorMessage(foundQ.error)} onRetry={() => void foundQ.refetch()} />
              ) : foundQ.data?.items.length === 0 ? (
                <p className="text-sm text-content-secondary">{t('common.no_results', { defaultValue: 'No results found' })}</p>
              ) : (
                (foundQ.data?.items ?? charges).map((c) => <ChargeCard key={c.chain_id} charge={c} actions={actions} />)
              )}
            </div>
          )}
        </>
      )}

      {editing && (
        <ChargeDialog rule={editing.rule} place={place} currency={currency} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); refresh(); }} />
      )}
      {withdrawing && <WithdrawDialog rule={withdrawing} onClose={() => setWithdrawing(null)} onDone={() => { setWithdrawing(null); refresh(); }} />}
      <ConfirmDialog
        open={reviewing !== null}
        variant="warning"
        title={t('local_charges.review', { defaultValue: 'Mark as reviewed' })}
        message={t('local_charges.review_confirm', { defaultValue: 'Have you compared the rate, the brackets and the dates with the source?' })}
        confirmLabel={t('local_charges.review', { defaultValue: 'Mark as reviewed' })}
        loading={reviewM.isPending}
        onConfirm={() => reviewing && reviewM.mutate(reviewing)}
        onCancel={() => setReviewing(null)}
      />
    </div>
  );
}
