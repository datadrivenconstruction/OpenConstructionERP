// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// A cost account made where it is missed: in the picker of a bill position.
// Whoever keeps the company's list can put the new account on it in one go.

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/shared/ui';
import { useHasPermission } from '@/shared/lib/permissionGates';
import type { ControlAccount } from '@/features/costmodel/api';
import { companyAccountsApi, type CompanyAccount } from '@/features/costmodel/companyAccountsApi';

export function NewCostAccountForm({
  projectId,
  initialCode,
  describeError,
  onCreated,
  onCancel,
}: {
  projectId: string;
  initialCode: string;
  describeError: (err: unknown) => string;
  onCreated: (account: ControlAccount) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const mayShare = useHasPermission('costmodel.manage');
  const [code, setCode] = useState(initialCode.slice(0, 80));
  const [title, setTitle] = useState('');
  const [share, setShare] = useState(false);
  // On the company list already; only the link to this project is still missing.
  const [company, setCompany] = useState<CompanyAccount | null>(null);

  const create = useMutation({
    meta: { suppressGlobalErrorToast: true },
    mutationFn: async () => {
      const data = { code: code.trim(), title: title.trim() };
      if (!share || !mayShare) return companyAccountsApi.createInProject(projectId, data);
      let shared = company;
      if (!shared) {
        shared = await companyAccountsApi.create(data);
        setCompany(shared);
        queryClient.invalidateQueries({ queryKey: ['company-accounts'] });
      }
      return companyAccountsApi.useInProject(projectId, shared.id);
    },
    onSuccess: (account) => {
      queryClient.invalidateQueries({ queryKey: ['spine-accounts', projectId] });
      queryClient.invalidateQueries({ queryKey: ['cost-structure', projectId] });
      queryClient.invalidateQueries({ queryKey: ['company-accounts'] });
      onCreated(account);
    },
  });
  const ready = !!code.trim() && !create.isPending;

  return (
    <div className="space-y-2 border-t border-border-light p-2" data-testid="new-cost-account">
      <div className="flex gap-2">
        <input
          className="oe-input-sm w-28"
          value={code}
          maxLength={80}
          disabled={!!company}
          autoFocus
          onChange={(e) => setCode(e.target.value)}
          placeholder={t('common.code', { defaultValue: 'Code' })}
          aria-label={t('common.code', { defaultValue: 'Code' })}
        />
        <input
          className="oe-input-sm flex-1"
          value={title}
          maxLength={255}
          disabled={!!company}
          onChange={(e) => setTitle(e.target.value)}
          placeholder={t('common.title', { defaultValue: 'Title' })}
          aria-label={t('common.title', { defaultValue: 'Title' })}
        />
      </div>
      {mayShare && (
        <label className="flex items-center gap-1.5 text-xs text-content-secondary">
          <input type="checkbox" checked={share} disabled={!!company} onChange={(e) => setShare(e.target.checked)} />
          {t('costmodel.company.share', { defaultValue: 'For all projects of the company' })}
        </label>
      )}
      {create.isError && (
        <p role="alert" className="text-xs text-semantic-error">
          {describeError(create.error)}
        </p>
      )}
      <div className="flex gap-2">
        <Button size="sm" variant="primary" disabled={!ready} loading={create.isPending} onClick={() => create.mutate()}>
          {t('common.create', { defaultValue: 'Create' })}
        </Button>
        <Button size="sm" variant="ghost" onClick={onCancel} disabled={create.isPending}>
          {t('common.cancel', { defaultValue: 'Cancel' })}
        </Button>
      </div>
    </div>
  );
}
