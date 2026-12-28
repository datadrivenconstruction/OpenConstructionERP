// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Does the schedule of values add up to the contract sum, and does every
// payment line know which BOQ positions it is measured from?

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { Download, Network } from 'lucide-react';

import { Button } from '@/shared/ui';
import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';
import { useHasPermission } from '@/shared/lib/permissionGates';
import { useToastStore } from '@/stores/useToastStore';
import { BreakdownFindings, SovBreakdownModal } from './SovBreakdownModal';
import { SpendPlanTable } from './SpendPlanTable';
import { breakdownKey, exportBreakdown, getBreakdown } from './sovBreakdownApi';
import { breakdownErrorText } from './sovBreakdownText';

export function SovBreakdownPanel({ contractId, projectId }: { contractId: string; projectId: string }) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const [open, setOpen] = useState(false);
  const canMap = useHasPermission('contracts.update');
  const { data, error, isLoading } = useQuery({
    queryKey: breakdownKey(contractId),
    queryFn: () => getBreakdown(contractId),
  });
  if (error && !data) {
    return (
      <p className="mt-3 text-sm text-semantic-error" role="alert">
        {t('contracts.breakdown_title', { defaultValue: 'Payment breakdown' })}: {breakdownErrorText(t, error)}
      </p>
    );
  }
  if (isLoading) {
    return (
      <p className="mt-3 text-sm text-content-tertiary" role="status">
        {t('common.loading', { defaultValue: 'Loading…' })}
      </p>
    );
  }
  if (!data?.lines || !data.findings) return null;
  const currency = data.currency || undefined;
  const mapped = data.lines.some((line) => line.sources.length > 0);
  // Most contracts never use the mapping: offer it, but show no totals or warnings about it.
  if (!mapped && !(data.can_edit && canMap)) return null;

  return (
    <div className="mt-3 rounded-lg border border-border-light p-3 text-sm" data-testid="breakdown-panel">
      <div className="flex flex-wrap items-center gap-2">
        <div className="me-auto min-w-0">
          <p className="font-medium text-content-primary">
            {t('contracts.breakdown_title', { defaultValue: 'Payment breakdown' })}
          </p>
          <p className="text-xs text-content-secondary">
            {t('contracts.breakdown_hint', {
              defaultValue:
                'Which BOQ positions each payment line covers, so a claim can take its percent complete from site progress.',
            })}
          </p>
        </div>
        {mapped && (
          <Button
            size="sm"
            variant="ghost"
            icon={<Download size={14} />}
            onClick={() =>
              exportBreakdown(contractId).catch((err) =>
                addToast({ type: 'error', title: breakdownErrorText(t, err) }),
              )
            }
          >
            {t('common.export', { defaultValue: 'Export' })}
          </Button>
        )}
        {data.can_edit && canMap && (
          <Button size="sm" variant="secondary" icon={<Network size={14} />} onClick={() => setOpen(true)}>
            {t('contracts.breakdown_open', { defaultValue: 'Map lines to the BOQ' })}
          </Button>
        )}
      </div>
      {mapped && (
        <>
          <p className="mt-2 text-xs text-content-secondary">
            {t('contracts.sov', { defaultValue: 'Schedule of Values' })}:{' '}
            <MoneyDisplay amount={data.scheduled_total} currency={currency} /> ·{' '}
            {t('contracts.sov_reconcile_contract_sum', { defaultValue: 'Contract sum to date' })}:{' '}
            <MoneyDisplay amount={data.contract_sum} currency={currency} />
          </p>
          <div className="mt-1">
            <BreakdownFindings findings={data.findings} />
          </div>
          <SpendPlanTable contractId={contractId} />
        </>
      )}
      {open && (
        <SovBreakdownModal contractId={contractId} projectId={projectId} onClose={() => setOpen(false)} />
      )}
    </div>
  );
}
