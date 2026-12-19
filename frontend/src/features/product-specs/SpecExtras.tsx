// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Pieces around a spec: client approval, candidate evidence, derived items,
 * project settings (Market & standards) and the chip on a BOQ position.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Badge, Button, Card, DateDisplay, SkeletonText } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { useDisplayQuantity } from '@/shared/hooks/useDisplayQuantity';
import { useToastStore } from '@/stores/useToastStore';
import { assembliesApi } from '@/features/assemblies/api';
import { productSpecsApi, type Candidate, type DerivedRule, type ProductSpec, type ProductSpecSettings } from './api';
import { isExpired, STATUS_VARIANT } from './logic';
import { fmtList, fmtQuantity } from '@/shared/lib/formatters';

const INPUT = 'rounded-md border border-border bg-surface-primary px-2 py-1 text-sm';

function useRefresh(projectId: string) {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: ['product-specs', projectId] });
    void qc.invalidateQueries({ queryKey: ['product-specs', 'exposure', projectId] });
    void qc.invalidateQueries({ queryKey: ['product-specs', 'events'] });
  };
}

/** "Client approval required" state with the action that records the client's sign-off. */
export function ClientApprovalBanner({ spec, canApprove }: { spec: ProductSpec; canApprove: boolean }) {
  const { t } = useTranslation();
  const [reference, setReference] = useState('');
  const refresh = useRefresh(spec.project_id);
  const addToast = useToastStore((s) => s.addToast);
  const m = useMutation({
    mutationFn: () => productSpecsApi.clientApprove(spec.id, reference.trim()),
    onSuccess: () => { setReference(''); refresh(); },
    onError: (e) => addToast({ type: 'error', title: getErrorMessage(e) }),
  });
  if (!spec.client_approval) return null;
  if (spec.client_approval === 'approved') {
    return (
      <p className="text-sm text-content-secondary">
        <Badge variant="success" size="sm">{t('product_specs.client.approved', { defaultValue: 'Client approved' })}</Badge>
        {spec.client_approval_ref && <span className="ms-2">{spec.client_approval_ref}</span>}
      </p>
    );
  }
  return (
    <div role="status" className="flex flex-wrap items-center gap-2 rounded-md border border-semantic-warning/40 bg-semantic-warning/5 p-3 text-sm">
      <Badge variant="warning" size="sm">{t('product_specs.client.required', { defaultValue: 'Client approval required' })}</Badge>
      <span className="text-content-secondary">
        {t('product_specs.client.why', { defaultValue: 'A named product without "or equal", or a supplier change over the project threshold, needs the client\'s sign-off.' })}
      </span>
      <label className="sr-only" htmlFor={`ps-client-${spec.id}`}>{t('product_specs.client.reference', { defaultValue: 'Client approval reference' })}</label>
      <input
        id={`ps-client-${spec.id}`}
        className={INPUT}
        placeholder={t('product_specs.client.reference', { defaultValue: 'Client approval reference' })}
        value={reference}
        onChange={(e) => setReference(e.target.value)}
      />
      <Button
        size="sm"
        variant="secondary"
        disabled={!canApprove || !reference.trim() || m.isPending}
        title={canApprove ? undefined : t('product_specs.needs_manager', { defaultValue: 'Needs manager role' })}
        onClick={() => m.mutate()}
      >
        {t('product_specs.client.record', { defaultValue: 'Record client approval' })}
      </Button>
    </div>
  );
}

/** Evidence each candidate holds (type, reference, issuer, expiry) and what it still lacks. */
export function EvidencePanel({ spec }: { spec: ProductSpec }) {
  const { t } = useTranslation();
  const today = new Date().toISOString().slice(0, 10);
  if (spec.candidates.length === 0) return null;
  return (
    <div className="space-y-3">
      <h3 className="text-sm font-semibold">{t('product_specs.evidence.title', { defaultValue: 'Evidence' })}</h3>
      {spec.candidates.map((c) => (
        <div key={c.id} className="rounded-md border border-border p-2 text-sm">
          <div className="mb-1 font-medium">{c.item_name || c.item_sku}</div>
          {(c.missing_evidence ?? []).length > 0 && (
            <p className="mb-1 text-semantic-warning">
              {t('product_specs.evidence.missing', { defaultValue: 'Missing or expired: {{list}}', list: fmtList(c.missing_evidence ?? []) })}
            </p>
          )}
          {(c.evidence ?? []).length === 0 ? (
            <p className="text-content-tertiary">{t('product_specs.evidence.none', { defaultValue: 'No documents recorded.' })}</p>
          ) : (
            <ul className="space-y-0.5">
              {(c.evidence ?? []).map((e) => (
                <li key={e.id} className="flex flex-wrap gap-2">
                  <span className="font-medium">{e.evidence_type}</span>
                  <span>{e.ref}</span>
                  {e.issuer && <span className="text-content-tertiary">{e.issuer}</span>}
                  {e.valid_until && (
                    <span className={isExpired(e.valid_until, today) ? 'text-semantic-error' : 'text-content-tertiary'}>
                      {isExpired(e.valid_until, today)
                        ? t('product_specs.evidence.expired', { defaultValue: 'expired' })
                        : t('product_specs.evidence.valid_until', { defaultValue: 'valid until' })}{' '}
                      <DateDisplay value={e.valid_until} />
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
          <EvidenceForm spec={spec} candidate={c} />
        </div>
      ))}
    </div>
  );
}

function EvidenceForm({ spec, candidate }: { spec: ProductSpec; candidate: Candidate }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ evidence_type: '', ref: '', issuer: '', valid_until: '' });
  const refresh = useRefresh(spec.project_id);
  const addToast = useToastStore((s) => s.addToast);
  const m = useMutation({
    mutationFn: () =>
      productSpecsApi.addEvidence(spec.id, candidate.id, {
        evidence_type: form.evidence_type.trim(),
        ref: form.ref.trim(),
        issuer: form.issuer.trim() || null,
        valid_until: form.valid_until || null,
      }),
    onSuccess: () => { setOpen(false); setForm({ evidence_type: '', ref: '', issuer: '', valid_until: '' }); refresh(); },
    onError: (e) => addToast({ type: 'error', title: getErrorMessage(e) }),
  });
  const wanted = Array.from(new Set(spec.required_params.map((p) => p.evidence_type).filter((x): x is string => !!x)));
  if (!open) {
    return (
      <Button size="sm" variant="ghost" className="mt-1" onClick={() => setOpen(true)}>
        {t('product_specs.evidence.add', { defaultValue: 'Add evidence' })}
      </Button>
    );
  }
  const field = (key: keyof typeof form, label: string, type = 'text') => (
    <label className="flex flex-col text-xs text-content-tertiary">
      {label}
      <input type={type} className={INPUT} value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} list={key === 'evidence_type' ? `ps-ev-${candidate.id}` : undefined} />
    </label>
  );
  return (
    <div className="mt-2 flex flex-wrap items-end gap-2">
      {field('evidence_type', t('product_specs.evidence.type', { defaultValue: 'Type' }))}
      <datalist id={`ps-ev-${candidate.id}`}>{wanted.map((w) => <option key={w} value={w} />)}</datalist>
      {field('ref', t('product_specs.evidence.ref', { defaultValue: 'Reference' }))}
      {field('issuer', t('product_specs.evidence.issuer', { defaultValue: 'Issuer' }))}
      {field('valid_until', t('product_specs.evidence.valid_until', { defaultValue: 'valid until' }), 'date')}
      <Button size="sm" variant="primary" disabled={!form.evidence_type.trim() || m.isPending} onClick={() => m.mutate()}>
        {t('common.save', { defaultValue: 'Save' })}
      </Button>
      <Button size="sm" variant="ghost" onClick={() => setOpen(false)}>{t('common.cancel', { defaultValue: 'Cancel' })}</Button>
    </div>
  );
}

/** Derived items (not modelled) quantified from the linked positions. */
export function DerivedRulesPanel({ spec }: { spec: ProductSpec }) {
  const { t } = useTranslation();
  const dq = useDisplayQuantity();
  const q = useQuery({ queryKey: ['product-specs', spec.project_id, 'derived', spec.id], queryFn: () => productSpecsApi.derived(spec.id) });
  if (!(spec.derived_rules ?? []).length) return null;
  if (q.isLoading) return <SkeletonText lines={2} />;
  const lines = q.data?.lines ?? [];
  return (
    <div className="space-y-1">
      <h3 className="text-sm font-semibold">{t('product_specs.derived.title', { defaultValue: 'Derived items (not modelled)' })}</h3>
      <table className="w-full text-sm">
        <thead className="text-xs text-content-tertiary">
          <tr>
            <th scope="col" className="py-1 text-start">{t('product_specs.derived.code', { defaultValue: 'Item' })}</th>
            <th scope="col" className="py-1 text-start">{t('product_specs.derived.factor', { defaultValue: 'Factor' })}</th>
            <th scope="col" className="py-1 text-end">{t('product_specs.derived.quantity', { defaultValue: 'Quantity' })}</th>
            <th scope="col" className="py-1 text-start">{t('product_specs.derived.source', { defaultValue: 'Source' })}</th>
          </tr>
        </thead>
        <tbody>
          {lines.map((l) => {
            const shown = l.quantity != null ? dq.convert(Number(l.quantity), l.unit ?? '') : null;
            return (
              <tr key={l.derived_code} className="border-t border-border">
                <td className="py-1">{l.derived_code} <span className="text-content-tertiary">{l.description}</span></td>
                <td className="py-1 tabular-nums">{l.factor ?? '-'}{l.waste_pct && Number(l.waste_pct) > 0 ? ` +${l.waste_pct}%` : ''}</td>
                <td className="py-1 text-end tabular-nums" dir="ltr">{shown ? `${fmtQuantity(shown.value, 3)} ${shown.unit}` : '-'}</td>
                <td className="py-1">
                  {l.applied ? l.source : <Badge variant="neutral" size="sm">{t('product_specs.derived.unsourced', { defaultValue: 'No source, not applied' })}</Badge>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

const EMPTY_RULE: DerivedRule = { derived_code: '', description: '', unit: '', basis: 'per_unit', factor: '', waste_pct: '0', source: '', component_id: null };

/** Add, edit or remove the derived rules of a spec; a rule may reuse an assembly component as its recipe. */
export function DerivedRulesEditor({ spec }: { spec: ProductSpec }) {
  const { t } = useTranslation();
  const refresh = useRefresh(spec.project_id);
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const rules = spec.derived_rules ?? [];
  const [editing, setEditing] = useState<number | 'new' | null>(null);
  const [form, setForm] = useState<DerivedRule>(EMPTY_RULE);
  const [search, setSearch] = useState('');
  const [assemblyId, setAssemblyId] = useState('');
  const assembliesQ = useQuery({
    queryKey: ['product-specs', 'assemblies', search],
    queryFn: () => assembliesApi.list({ q: search, limit: '20' }),
    enabled: editing !== null && search.trim().length >= 2,
  });
  const componentsQ = useQuery({
    queryKey: ['product-specs', 'assembly', assemblyId],
    queryFn: () => assembliesApi.get(assemblyId),
    enabled: !!assemblyId,
  });
  const m = useMutation({
    mutationFn: (next: DerivedRule[]) => productSpecsApi.updateDerivedRules(spec.id, next),
    onSuccess: () => {
      setEditing(null);
      refresh();
      void qc.invalidateQueries({ queryKey: ['product-specs', spec.project_id, 'derived', spec.id] });
    },
    onError: (e) => addToast({ type: 'error', title: getErrorMessage(e) }),
  });
  const clean = (r: DerivedRule): DerivedRule => ({ ...r, factor: r.factor === '' ? null : r.factor, derived_code: r.derived_code.trim() });
  const save = () => {
    const row = clean(form);
    m.mutate(editing === 'new' ? [...rules, row] : rules.map((r, i) => (i === editing ? row : r)));
  };
  const open = (idx: number | 'new') => {
    setForm(idx === 'new' ? EMPTY_RULE : { ...EMPTY_RULE, ...rules[idx] });
    setAssemblyId('');
    setSearch('');
    setEditing(idx);
  };
  const field = (key: 'derived_code' | 'description' | 'unit' | 'factor' | 'waste_pct' | 'source', label: string, width = 'w-28') => (
    <label className="flex flex-col text-xs text-content-tertiary">
      {label}
      <input className={`${INPUT} ${width}`} value={String(form[key] ?? '')} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />
    </label>
  );
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold">{t('product_specs.rules.title', { defaultValue: 'Derived rules' })}</h3>
        {editing === null && (
          <Button size="sm" variant="secondary" onClick={() => open('new')}>{t('product_specs.rules.add', { defaultValue: 'Add rule' })}</Button>
        )}
      </div>
      {rules.length > 0 && (
        <ul className="space-y-1 text-sm">
          {rules.map((r, i) => (
            <li key={`${r.derived_code}-${i}`} className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{r.derived_code}</span>
              <span className="text-content-tertiary">{r.description}</span>
              <span className="tabular-nums">{r.factor ?? '-'} {r.unit}</span>
              <Button size="sm" variant="ghost" onClick={() => open(i)}>{t('common.edit', { defaultValue: 'Edit' })}</Button>
              <Button size="sm" variant="ghost" disabled={m.isPending} onClick={() => m.mutate(rules.filter((_, j) => j !== i))}>
                {t('common.remove', { defaultValue: 'Remove' })}
              </Button>
            </li>
          ))}
        </ul>
      )}
      {editing !== null && (
        <div className="space-y-2 rounded-md border border-border p-2">
          <div className="flex flex-wrap items-end gap-2">
            {field('derived_code', t('product_specs.derived.code', { defaultValue: 'Item' }))}
            {field('description', t('common.description', { defaultValue: 'Description' }), 'w-48')}
            {field('unit', t('product_specs.req.unit', { defaultValue: 'Unit' }), 'w-20')}
            {field('factor', t('product_specs.derived.factor', { defaultValue: 'Factor' }), 'w-20')}
            {field('waste_pct', t('product_specs.rules.waste', { defaultValue: 'Waste %' }), 'w-20')}
            {field('source', t('product_specs.derived.source', { defaultValue: 'Source' }), 'w-48')}
          </div>
          <div className="flex flex-wrap items-end gap-2">
            <label className="flex flex-col text-xs text-content-tertiary">
              {t('product_specs.rules.component', { defaultValue: 'Reuse an assembly component' })}
              <input className={`${INPUT} w-48`} value={search} placeholder={t('product_specs.rules.search', { defaultValue: 'Search assemblies' })} onChange={(e) => setSearch(e.target.value)} />
            </label>
            {(assembliesQ.data?.items ?? []).length > 0 && (
              <select aria-label={t('product_specs.rules.search', { defaultValue: 'Search assemblies' })} className={INPUT} value={assemblyId} onChange={(e) => setAssemblyId(e.target.value)}>
                <option value="">-</option>
                {(assembliesQ.data?.items ?? []).map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}
              </select>
            )}
            {(componentsQ.data?.components ?? []).length > 0 && (
              <select
                aria-label={t('product_specs.rules.component', { defaultValue: 'Reuse an assembly component' })}
                className={INPUT}
                value={form.component_id ?? ''}
                onChange={(e) => {
                  const c = componentsQ.data?.components.find((x) => x.id === e.target.value);
                  setForm(c ? { ...form, component_id: c.id, description: form.description || c.description, unit: form.unit || c.unit, factor: form.factor || String(c.factor) } : { ...form, component_id: null });
                }}
              >
                <option value="">-</option>
                {(componentsQ.data?.components ?? []).map((c) => <option key={c.id} value={c.id}>{c.description} ({c.unit})</option>)}
              </select>
            )}
          </div>
          <div className="flex gap-2">
            <Button size="sm" variant="primary" disabled={!form.derived_code.trim() || m.isPending} onClick={save}>{t('common.save', { defaultValue: 'Save' })}</Button>
            <Button size="sm" variant="ghost" onClick={() => setEditing(null)}>{t('common.cancel', { defaultValue: 'Cancel' })}</Button>
          </div>
        </div>
      )}
    </div>
  );
}

/** Market & standards > Product specs: the few settings a project needs. */
export function ProductSpecsSettingsCard({ projectId }: { projectId: string }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const q = useQuery({ queryKey: ['product-specs', projectId, 'settings'], queryFn: () => productSpecsApi.settings(projectId), enabled: !!projectId });
  const m = useMutation({
    mutationFn: (body: ProductSpecSettings) => productSpecsApi.saveSettings(projectId, body),
    onSuccess: (data) => qc.setQueryData(['product-specs', projectId, 'settings'], data),
    onError: (e) => addToast({ type: 'error', title: getErrorMessage(e) }),
  });
  if (!projectId) return null;
  const s = q.data;
  const save = (patch: Partial<ProductSpecSettings>) => s && m.mutate({ ...s, ...patch });
  return (
    <Card className="space-y-3 p-4">
      <div>
        <h3 className="text-sm font-semibold">{t('product_specs.title', { defaultValue: 'Product specs' })}</h3>
        <p className="text-xs text-content-tertiary">{t('product_specs.settings.hint', { defaultValue: 'How unconfirmed products are priced and who signs off a change.' })}</p>
      </div>
      {!s ? (
        <SkeletonText lines={3} />
      ) : (
        <div className="grid gap-3 text-sm sm:grid-cols-2">
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={s.price_unconfirmed_at_benchmark} onChange={(e) => save({ price_unconfirmed_at_benchmark: e.target.checked })} />
            {t('product_specs.settings.price_at_benchmark', { defaultValue: 'Price unconfirmed products at benchmark' })}
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={s.public_procurement} onChange={(e) => save({ public_procurement: e.target.checked })} />
            {t('product_specs.settings.public', { defaultValue: 'Public client (product-neutral specification rules apply)' })}
          </label>
          <label className="flex flex-col gap-1">
            {t('product_specs.settings.cutoff', { defaultValue: 'Placeholders become a warning from stage' })}
            <select className={INPUT} value={s.cutoff_stage} onChange={(e) => save({ cutoff_stage: e.target.value as ProductSpecSettings['cutoff_stage'] })}>
              {(['concept', 'design', 'tender', 'construction', 'handover'] as const).map((st) => (
                <option key={st} value={st}>{t(`project_wizard.phase_opt.${st}`, { defaultValue: st })}</option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1">
            {t('product_specs.settings.threshold', { defaultValue: 'Client approval above variance (%)' })}
            <input
              type="number"
              min={0}
              max={100}
              step="0.5"
              className={`${INPUT} w-28`}
              defaultValue={s.client_approval_threshold_pct}
              onBlur={(e) => e.target.value !== s.client_approval_threshold_pct && save({ client_approval_threshold_pct: e.target.value })}
            />
          </label>
        </div>
      )}
    </Card>
  );
}

/** Chip on a BOQ position row: the spec it is priced on, or "Link to product spec..." / "Create spec". */
export function BoqPositionSpecChip({
  projectId,
  position,
  specs,
}: {
  projectId: string;
  position: { id: string; description: string; unit: string; unit_rate?: string | number | null; classification_ref?: string | null };
  specs: { id: string; code: string; status: ProductSpec['status'] }[] | undefined;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const refresh = useRefresh(projectId);
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const listQ = useQuery({ queryKey: ['product-specs', projectId], queryFn: () => productSpecsApi.list(projectId), enabled: open });
  const done = () => { setOpen(false); refresh(); void qc.invalidateQueries({ queryKey: ['product-specs', projectId, 'by-position'] }); };
  const linkM = useMutation({
    mutationFn: (specId: string) => productSpecsApi.linkPositions(specId, [position.id]),
    onSuccess: done,
    onError: (e) => addToast({ type: 'error', title: getErrorMessage(e) }),
  });
  const createM = useMutation({
    mutationFn: () =>
      productSpecsApi.create({
        project_id: projectId,
        code: `PS-${position.id.slice(0, 6).toUpperCase()}`,
        name: position.description.slice(0, 255) || position.id,
        spec_type: 'performance',
        unit: position.unit || 'pcs',
        benchmark_unit_rate: position.unit_rate != null && position.unit_rate !== '' ? String(position.unit_rate) : null,
        currency: '',
        required_params: [],
        position_ids: [position.id],
        classification_ref: position.classification_ref ?? null,
      }),
    onSuccess: done,
    onError: (e) => addToast({ type: 'error', title: getErrorMessage(e) }),
  });
  if (specs && specs.length > 0) {
    return (
      <span className="inline-flex flex-wrap gap-1">
        {specs.map((s) => (
          <Link key={s.id} to={`/product-specs/${s.id}`} onClick={(e) => e.stopPropagation()}>
            <Badge variant={STATUS_VARIANT[s.status]} size="sm">
              {t('product_specs.chip', { defaultValue: 'Spec: {{code}} {{status}}', code: s.code, status: t(`product_specs.status.${s.status}`, { defaultValue: s.status }) })}
            </Badge>
          </Link>
        ))}
      </span>
    );
  }
  return (
    <span className="relative inline-block" onClick={(e) => e.stopPropagation()}>
      <button type="button" className="text-xs text-content-tertiary hover:underline" onClick={() => setOpen((o) => !o)}>
        {t('product_specs.link.action', { defaultValue: 'Link to product spec...' })}
      </button>
      {open && (
        <span className="absolute z-20 mt-1 flex w-64 flex-col gap-1 rounded-md border border-border bg-surface-primary p-2 shadow-lg">
          {(listQ.data ?? []).map((s) => (
            <button key={s.id} type="button" className="text-start text-sm hover:underline" disabled={linkM.isPending} onClick={() => linkM.mutate(s.id)}>
              {s.code} <span className="text-content-tertiary">{s.name}</span>
            </button>
          ))}
          <Button size="sm" variant="secondary" disabled={createM.isPending} onClick={() => createM.mutate()}>
            {t('product_specs.link.create', { defaultValue: 'Create spec from position' })}
          </Button>
        </span>
      )}
    </span>
  );
}

/** Specs per position for a project, one request for the whole grid. */
export function useSpecsByPosition(projectId: string | null | undefined, enabled = true) {
  return useQuery({
    queryKey: ['product-specs', projectId ?? '', 'by-position'],
    queryFn: () => productSpecsApi.specsByPosition(projectId ?? ''),
    enabled: !!projectId && enabled,
    staleTime: 30_000,
  });
}
