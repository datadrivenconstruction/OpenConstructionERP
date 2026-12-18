// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The estimate builder tools of one bill, in a strip under the toolbar: pricing mode of the
 * selected line, the client view without hours, company column layouts, the update of
 * quantities from linked measurements, and a tender package from the selected lines.
 */

import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { Button } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { priceRoundApi } from '@/features/tendering/priceRoundApi';
import { useToastStore } from '@/stores/useToastStore';

import { estimateToolsApi, type PricingMode } from './estimateToolsApi';
import { PricingModeSwitch } from './PricingModeSwitch';
import { takeoffUpdateToast } from './updateFromTakeoff';

interface ToolsPosition {
  id: string;
  unit?: string | null;
  unit_rate?: string | number | null;
  metadata?: Record<string, unknown> | null;
}

interface EstimateToolsBarProps {
  boqId: string;
  boqName: string;
  projectId: string;
  positions: ToolsPosition[];
  selectedIds: string[];
  readOnly: boolean;
}

export function EstimateToolsBar({ boqId, boqName, projectId, positions, selectedIds, readOnly }: EstimateToolsBarProps) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const toast = useToastStore((s) => s.addToast);
  const [open, setOpen] = useState(false);
  const [clientView, setClientView] = useState(false);
  const [layoutName, setLayoutName] = useState('');
  const [layoutId, setLayoutId] = useState('');

  const refetch = () => qc.invalidateQueries({ queryKey: ['boq', boqId] });
  const fail = (e: unknown) => toast({ type: 'error', title: getErrorMessage(e) });

  const layouts = useQuery({ queryKey: ['boq-layouts'], queryFn: estimateToolsApi.layouts, enabled: open });
  const view = useQuery({
    queryKey: ['boq-client-view', boqId],
    queryFn: () => estimateToolsApi.clientView(boqId),
    enabled: open && clientView,
  });

  const sync = useMutation({
    mutationFn: () => estimateToolsApi.syncMeasurementLinks(boqId),
    onSuccess: (r) => {
      const skipped = r.skipped ?? [];
      const lines = skipped.slice(0, 5).map((s) => `${s.ordinal}: ${takeoffUpdateToast(t, s).title}`);
      if (skipped.length > lines.length) lines.push(`+${skipped.length - lines.length}`);
      toast({
        type: skipped.length > 0 ? 'warning' : 'success',
        title: t('boq.tools.sync_result', { defaultValue: 'Quantities updated: {{n}}', n: r.changed.length }),
        ...(lines.length > 0 ? { message: lines.join('\n') } : {}),
      });
      refetch();
    },
    onError: fail,
  });
  const saveLayout = useMutation({
    mutationFn: () => estimateToolsApi.saveLayout({ name: layoutName.trim(), boq_id: boqId }),
    onSuccess: () => {
      setLayoutName('');
      qc.invalidateQueries({ queryKey: ['boq-layouts'] });
    },
    onError: fail,
  });
  const applyLayout = useMutation({
    mutationFn: () => estimateToolsApi.applyLayout(layoutId, { boq_id: boqId }),
    onSuccess: refetch,
    onError: fail,
  });
  const makePackage = useMutation({
    mutationFn: () =>
      priceRoundApi.createFromPositions({
        project_id: projectId,
        boq_id: boqId,
        package_name: boqName,
        position_ids: selectedIds,
      }),
    onSuccess: () => toast({ type: 'success', title: t('boq.tools.package_created', { defaultValue: 'Package created' }) }),
    onError: fail,
  });

  const single = selectedIds.length === 1 ? positions.find((p) => p.id === selectedIds[0]) : undefined;
  const meta = (single?.metadata ?? {}) as Record<string, unknown>;
  const resources = Array.isArray(meta.resources) ? meta.resources : [];

  return (
    <div className="mb-2 rounded-lg border border-border-light px-3 py-2" data-testid="estimate-tools-bar">
      <button
        type="button"
        className="text-sm font-medium"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        {t('boq.tools.title', { defaultValue: 'Estimate tools' })}
      </button>
      {open && (
        <div className="mt-2 flex flex-wrap items-start gap-x-6 gap-y-3">
          {single && !readOnly && (
            <PricingModeSwitch
              key={single.id}
              positionId={single.id}
              mode={(meta.pricing_mode as PricingMode | undefined) ?? null}
              unitRate={String(single.unit_rate ?? '0')}
              hasResources={resources.length > 0}
              onChanged={refetch}
            />
          )}
          <div className="flex flex-col gap-1">
            <Button size="sm" variant="secondary" disabled={readOnly || sync.isPending} onClick={() => sync.mutate()}>
              {t('boq.tools.sync_measurements', { defaultValue: 'Update from measurements' })}
            </Button>
            <Button
              size="sm"
              variant="secondary"
              disabled={makePackage.isPending || selectedIds.length === 0}
              title={
                selectedIds.length === 0
                  ? t('boq.tools.select_lines', { defaultValue: 'Select lines in the bill first' })
                  : undefined
              }
              onClick={() => makePackage.mutate()}
            >
              {t('boq.tools.make_package', { defaultValue: 'Package from selected lines' })}
            </Button>
            <Button size="sm" variant="ghost" aria-pressed={clientView} onClick={() => setClientView(!clientView)}>
              {t('boq.tools.client_view', { defaultValue: 'Client view' })}
            </Button>
          </div>
          <div className="flex flex-col gap-1">
            <span className="text-xs font-medium">{t('boq.tools.layouts', { defaultValue: 'Column layouts' })}</span>
            <div className="flex gap-1">
              <select
                className="oe-input"
                aria-label={t('boq.tools.layouts', { defaultValue: 'Column layouts' })}
                value={layoutId}
                onChange={(e) => setLayoutId(e.target.value)}
              >
                <option value="">{t('boq.tools.layout_none', { defaultValue: 'No layout chosen' })}</option>
                {(layouts.data?.items ?? []).map((l) => (
                  <option key={l.id} value={l.id}>
                    {l.name}
                  </option>
                ))}
              </select>
              <Button size="sm" disabled={readOnly || !layoutId || applyLayout.isPending} onClick={() => applyLayout.mutate()}>
                {t('boq.tools.layout_apply', { defaultValue: 'Apply' })}
              </Button>
            </div>
            <div className="flex gap-1">
              <input
                className="oe-input"
                value={layoutName}
                placeholder={t('boq.tools.layout_name', { defaultValue: 'Layout name' })}
                aria-label={t('boq.tools.layout_name', { defaultValue: 'Layout name' })}
                onChange={(e) => setLayoutName(e.target.value)}
              />
              <Button size="sm" disabled={!layoutName.trim() || saveLayout.isPending} onClick={() => saveLayout.mutate()}>
                {t('boq.tools.layout_save', { defaultValue: 'Save columns as layout' })}
              </Button>
            </div>
          </div>
        </div>
      )}
      {open && clientView && (
        <div className="mt-3 overflow-auto" data-testid="client-view">
          <p className="text-xs text-content-secondary">
            {t('boq.tools.client_view_hint', { defaultValue: 'Quantities, prices and totals only, no hours or resources' })}
          </p>
          <table className="w-full text-sm">
            <tbody>
              {(view.data?.positions ?? []).map((r) => (
                <tr key={r.id} className={r.is_section ? 'font-medium' : ''}>
                  <td className="pr-3">{r.ordinal}</td>
                  <td className="pr-3">{r.description}</td>
                  <td className="pr-3 text-right">{r.is_section ? '' : `${r.quantity} ${r.unit}`}</td>
                  <td className="pr-3 text-right">{r.is_section ? '' : r.unit_rate}</td>
                  <td className="text-right">{r.total}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
