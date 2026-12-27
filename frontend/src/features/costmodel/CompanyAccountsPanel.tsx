// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The company's own cost accounts: keep the list, take one over into this
// project, and see the same account side by side in every project you may
// open. Each project is shown in its own currency; nothing is added up.

import { Fragment, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ChevronDown, ChevronRight, Plus } from 'lucide-react';
import { Button, ConfirmDialog } from '@/shared/ui';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { useHasPermission } from '@/shared/lib/permissionGates';
import { getErrorMessage } from '@/shared/lib/api';
import { formatCurrency } from '@/shared/lib/money';
import { getNumberLocale } from '@/stores/usePreferencesStore';
import { costModelApi } from './api';
import { companyAccountsApi, type CompanyAccount } from './companyAccountsApi';

function Comparison({ accountId }: { accountId: string }) {
  const { t } = useTranslation();
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['company-accounts', 'compare', accountId],
    queryFn: () => companyAccountsApi.compare(accountId),
    staleTime: 30_000,
  });
  if (isLoading) return <p className="text-xs text-content-tertiary">{t('common.loading', { defaultValue: 'Loading...' })}</p>;
  if (isError) return <p role="alert" className="text-xs text-semantic-error">{getErrorMessage(error)}</p>;
  if (!data?.projects.length) {
    return (
      <p className="text-xs text-content-tertiary">
        {t('costmodel.company.unused', { defaultValue: 'No project you can open uses this account yet.' })}
      </p>
    );
  }
  return (
    <>
      <table className="oe-table-compact w-full" data-testid="company-account-comparison">
        <thead>
          <tr className="text-content-tertiary">
            <th>{t('common.project', { defaultValue: 'Project' })}</th>
            <th className="text-right">{t('costmodel.spine.col_estimate', { defaultValue: 'Estimate' })}</th>
            <th className="text-right">{t('costmodel.spine.col_budget', { defaultValue: 'Budget' })}</th>
            <th className="text-right">{t('costmodel.spine.col_committed', { defaultValue: 'Committed' })}</th>
            <th className="text-right">{t('costmodel.spine.col_actual', { defaultValue: 'Actual' })}</th>
          </tr>
        </thead>
        <tbody>
          {data.projects.map((p) => (
            <tr key={p.project_id}>
              <td>
                <Link to={`/projects/${p.project_id}`} className="text-oe-blue-text hover:underline">
                  {p.project_name}
                </Link>
              </td>
              {([p.estimate, p.budget, p.committed, p.actual] as const).map((amount, i) => (
                <td key={i} className="text-right tabular-nums">
                  {formatCurrency(amount, p.currency, getNumberLocale())}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {data.truncated && (
        <p className="mt-1 text-xs text-content-tertiary">
          {t('costmodel.company.truncated', { defaultValue: 'More projects use this account than are shown here.' })}
        </p>
      )}
    </>
  );
}

export function CompanyAccountsPanel({ projectId }: { projectId: string }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const mayManage = useHasPermission('costmodel.manage');
  const mayWrite = useHasPermission('costmodel.write');
  const [openId, setOpenId] = useState<string | null>(null);
  const [code, setCode] = useState('');
  const [title, setTitle] = useState('');
  const [showArchived, setShowArchived] = useState(false);
  const { confirm, ...confirmProps } = useConfirm();

  const { data: accounts = [], isLoading, isError, error } = useQuery({
    queryKey: ['company-accounts', showArchived ? 'list-all' : 'list'],
    queryFn: () => (showArchived ? companyAccountsApi.listAll() : companyAccountsApi.list()),
    staleTime: 60_000,
  });
  const { data: projectAccounts = [] } = useQuery({
    queryKey: ['spine-accounts', projectId],
    queryFn: () => costModelApi.getSpineAccounts(projectId),
    staleTime: 60_000,
  });
  const linked = new Set(projectAccounts.map((a) => a.company_account_id).filter(Boolean));

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['company-accounts'] });
    queryClient.invalidateQueries({ queryKey: ['spine-accounts', projectId] });
    queryClient.invalidateQueries({ queryKey: ['cost-structure', projectId] });
    queryClient.invalidateQueries({ queryKey: ['spine', projectId] });
  };
  const create = useMutation({
    mutationFn: () => companyAccountsApi.create({ code: code.trim(), title: title.trim() }),
    onSuccess: () => {
      setCode('');
      setTitle('');
      refresh();
    },
  });
  const use = useMutation({
    mutationFn: (id: string) => companyAccountsApi.useInProject(projectId, id),
    onSuccess: refresh,
  });
  const setActive = useMutation({
    mutationFn: ({ id, active }: { id: string; active: boolean }) => companyAccountsApi.update(id, { is_active: active }),
    onSuccess: refresh,
  });
  const archive = async (account: CompanyAccount) => {
    const ok = await confirm({
      title: `${account.code} ${account.title}`.trim(),
      message: t('costmodel.company.archive_confirm', {
        defaultValue:
          'Archive this account? Projects can no longer take it over. Projects that already use it keep it, and its code stays taken. You can restore it later.',
      }),
      confirmLabel: t('common.archive', { defaultValue: 'Archive' }),
      variant: 'warning',
    });
    if (ok) setActive.mutate({ id: account.id, active: false });
  };

  return (
    <section className="rounded-xl border border-border-light bg-surface-elevated/90 p-4" data-testid="company-accounts">
      <h3 className="text-sm font-semibold text-content-primary">
        {t('costmodel.company.title', { defaultValue: 'Company accounts' })}
      </h3>
      <p className="mb-3 text-xs text-content-tertiary">
        {t('costmodel.company.intro', {
          defaultValue: 'One list for all projects. Take an account over here, or open it to compare projects.',
        })}
      </p>
      {isLoading && <p className="text-xs text-content-tertiary">{t('common.loading', { defaultValue: 'Loading...' })}</p>}
      {isError && <p role="alert" className="text-xs text-semantic-error">{getErrorMessage(error)}</p>}
      {mayManage && (
        <label className="mb-2 flex w-fit items-center gap-1.5 text-xs text-content-secondary">
          <input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />
          {t('costmodel.company.show_archived', { defaultValue: 'Show archived accounts' })}
        </label>
      )}
      {accounts.length > 0 && (
        <table className="oe-table-compact w-full">
          <tbody>
            {accounts.map((a) => (
              <Fragment key={a.id}>
                <tr>
                  <td>
                    <button
                      type="button"
                      aria-expanded={openId === a.id}
                      onClick={() => setOpenId(openId === a.id ? null : a.id)}
                      className={`inline-flex items-center gap-1.5 text-start hover:text-oe-blue-text ${a.is_active ? '' : 'text-content-tertiary'}`}
                    >
                      {openId === a.id ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}
                      <span className="font-mono text-xs">{a.code}</span>
                      <span>{a.title}</span>
                    </button>
                  </td>
                  <td className="w-px whitespace-nowrap text-right">
                    {mayWrite && a.is_active && !linked.has(a.id) && (
                      <Button size="sm" variant="ghost" disabled={use.isPending} onClick={() => use.mutate(a.id)}>
                        {t('costmodel.company.use', { defaultValue: 'Use in this project' })}
                      </Button>
                    )}
                    {mayManage && (
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={setActive.isPending}
                        onClick={() => (a.is_active ? void archive(a) : setActive.mutate({ id: a.id, active: true }))}
                      >
                        {a.is_active
                          ? t('common.archive', { defaultValue: 'Archive' })
                          : t('boq.restore', { defaultValue: 'Restore' })}
                      </Button>
                    )}
                  </td>
                </tr>
                {openId === a.id && (
                  <tr>
                    <td colSpan={2} className="bg-surface-secondary/40 p-3">
                      <Comparison accountId={a.id} />
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      )}
      {mayManage && (
        <form
          className="mt-3 flex flex-wrap gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (code.trim() && !create.isPending) create.mutate();
          }}
        >
          <input
            className="oe-input-sm w-28"
            value={code}
            maxLength={80}
            onChange={(e) => setCode(e.target.value)}
            placeholder={t('common.code', { defaultValue: 'Code' })}
            aria-label={t('common.code', { defaultValue: 'Code' })}
          />
          <input
            className="oe-input-sm min-w-40 flex-1"
            value={title}
            maxLength={255}
            onChange={(e) => setTitle(e.target.value)}
            placeholder={t('common.title', { defaultValue: 'Title' })}
            aria-label={t('common.title', { defaultValue: 'Title' })}
          />
          <Button size="sm" variant="secondary" type="submit" icon={<Plus size={12} />} disabled={!code.trim()} loading={create.isPending}>
            {t('common.create', { defaultValue: 'Create' })}
          </Button>
        </form>
      )}
      <ConfirmDialog {...confirmProps} />
    </section>
  );
}
