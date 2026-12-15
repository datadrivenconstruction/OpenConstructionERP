// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Company-wide AI default (admin): provider, Azure OpenAI deployment, key, spend cap, test button. */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { tenantAiApi } from './aiTakeoffApi';

export function AiTenantSettingsCard() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const q = useQuery({ queryKey: ['ai-tenant-settings'], queryFn: tenantAiApi.get });
  const [provider, setProvider] = useState('');
  const [model, setModel] = useState('');
  const [endpoint, setEndpoint] = useState('');
  const [version, setVersion] = useState('');
  const [key, setKey] = useState('');
  const [cap, setCap] = useState('');

  useEffect(() => {
    const d = q.data;
    if (!d) return;
    setProvider(d.provider);
    setModel(d.model);
    setEndpoint(d.azure_endpoint);
    setVersion(d.azure_api_version);
    setCap(d.cost_cap_usd == null ? '' : String(d.cost_cap_usd));
  }, [q.data]);

  const fail = (e: unknown) =>
    addToast({ type: 'error', title: t('takeoff_ai.action_failed', { defaultValue: 'That did not work' }), message: e instanceof Error ? e.message : '' });
  const save = useMutation({
    mutationFn: () =>
      tenantAiApi.save({
        provider,
        model,
        api_key: key === '' ? null : key,
        azure_endpoint: endpoint,
        azure_api_version: version,
        cost_cap_usd: cap === '' ? null : Number(cap),
      }),
    onSuccess: () => {
      setKey('');
      addToast({ type: 'success', title: t('takeoff_ai.tenant_saved', { defaultValue: 'Company AI default saved' }) });
      void qc.invalidateQueries({ queryKey: ['ai-tenant-settings'] });
    },
    onError: fail,
  });
  const test = useMutation({
    mutationFn: tenantAiApi.test,
    onSuccess: (r) =>
      addToast(
        r.ok
          ? { type: 'success', title: t('takeoff_ai.test_ok', { defaultValue: 'Connection works ({{ms}} ms)', ms: r.latency_ms }) }
          : { type: 'error', title: t('takeoff_ai.test_failed', { defaultValue: 'Connection failed' }), message: t(`takeoff_ai.test_err_${r.error}`, { defaultValue: r.error ?? '' }) },
      ),
    onError: fail,
  });

  const azure = provider === 'azure_openai';
  return (
    <section className="rounded-lg border border-border bg-surface-elevated p-4 lg:col-span-2" data-testid="ai-tenant-card">
      <h3 className="text-sm font-semibold">{t('takeoff_ai.tenant_title', { defaultValue: 'Company AI default' })}</h3>
      <p className="mt-1 text-xs text-content-tertiary">
        {t('takeoff_ai.tenant_hint', { defaultValue: 'Used by everyone who has not saved a key of their own. The key is stored encrypted and is never shown again.' })}
      </p>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <label className="text-2xs font-semibold text-content-tertiary">
          {t('takeoff_ai.tenant_provider', { defaultValue: 'Provider' })}
          <select value={provider} onChange={(e) => setProvider(e.target.value)} className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" data-testid="ai-tenant-provider">
            <option value="">{t('takeoff_ai.tenant_none', { defaultValue: 'Not set' })}</option>
            {(q.data?.providers ?? []).map((p) => <option key={p} value={p}>{p === 'azure_openai' ? 'Azure OpenAI' : p}</option>)}
          </select>
        </label>
        <label className="text-2xs font-semibold text-content-tertiary">
          {azure ? t('takeoff_ai.tenant_deployment', { defaultValue: 'Deployment name' }) : t('takeoff_ai.tenant_model', { defaultValue: 'Model' })}
          <input value={model} onChange={(e) => setModel(e.target.value)} className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" />
        </label>
        {azure && (
          <>
            <label className="text-2xs font-semibold text-content-tertiary">
              {t('takeoff_ai.tenant_endpoint', { defaultValue: 'Azure endpoint' })}
              <input value={endpoint} placeholder="https://name.openai.azure.com" onChange={(e) => setEndpoint(e.target.value)} className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" data-testid="ai-tenant-endpoint" />
            </label>
            <label className="text-2xs font-semibold text-content-tertiary">
              {t('takeoff_ai.tenant_api_version', { defaultValue: 'API version' })}
              <input value={version} onChange={(e) => setVersion(e.target.value)} className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" />
            </label>
          </>
        )}
        <label className="text-2xs font-semibold text-content-tertiary">
          {t('takeoff_ai.tenant_key', { defaultValue: 'API key' })}
          <input type="password" autoComplete="off" value={key} placeholder={q.data?.api_key_set ? '••••••••' : ''} onChange={(e) => setKey(e.target.value)} className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" />
        </label>
        <label className="text-2xs font-semibold text-content-tertiary">
          {t('takeoff_ai.tenant_cap', { defaultValue: 'Spend cap per user and day (USD)' })}
          <input type="number" min={0} step={0.5} value={cap} onChange={(e) => setCap(e.target.value)} className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm" />
        </label>
      </div>
      <div className="mt-3 flex gap-2">
        <Button size="sm" onClick={() => save.mutate()} disabled={save.isPending} data-testid="ai-tenant-save">{t('common.save', { defaultValue: 'Save' })}</Button>
        <Button size="sm" variant="secondary" onClick={() => test.mutate()} disabled={test.isPending || !q.data?.configured} data-testid="ai-tenant-test">
          {t('takeoff_ai.tenant_test', { defaultValue: 'Test connection' })}
        </Button>
      </div>
    </section>
  );
}
