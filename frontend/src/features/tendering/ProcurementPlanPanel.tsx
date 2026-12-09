// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Procurement plan of a bill: one row per trade (top-level section) with its
 * budget, state and packages, plus the action that raises one draft package for
 * every trade nobody is buying yet.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Layers } from 'lucide-react';
import { Badge, Button, Card } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { formatCurrency } from '@/shared/lib/money';
import {
  getProcurementPlan,
  getProcurementPlanValidation,
  splitBoqIntoPackages,
  type PlanSectionState,
} from './api';

const STATE_VARIANT: Record<PlanSectionState, 'neutral' | 'warning' | 'blue' | 'success'> = {
  unpackaged: 'neutral',
  partial: 'warning',
  out_to_tender: 'blue',
  awarded: 'success',
};

interface Props {
  projectId: string;
  boqs: Array<{ id: string; name: string }>;
  currency: string;
  onOpenPackage: (packageId: string) => void;
  onSplit: () => void;
}

export function ProcurementPlanPanel({ projectId, boqs, currency, onOpenPackage, onSplit }: Props) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const queryClient = useQueryClient();
  const [picked, setPicked] = useState('');
  const boqId = picked || boqs[0]?.id || '';

  const planKey = ['procurement-plan', projectId, boqId];
  const plan = useQuery({
    queryKey: planKey,
    queryFn: () => getProcurementPlan(projectId, boqId),
    enabled: !!boqId,
  });
  const rules = useQuery({
    queryKey: [...planKey, 'validation'],
    queryFn: () => getProcurementPlanValidation(projectId, boqId),
    enabled: !!boqId,
  });

  const split = useMutation({
    mutationFn: () => splitBoqIntoPackages(projectId, boqId),
    onSuccess: (created) => {
      queryClient.invalidateQueries({ queryKey: ['procurement-plan', projectId] });
      onSplit();
      addToast({
        type: 'success',
        title: t('tendering.plan_split_done', {
          defaultValue: '{{n}} package(s) raised',
          n: created.length,
        }),
      });
    },
    onError: (e: Error) =>
      addToast({ type: 'error', title: t('tendering.plan_split_failed', { defaultValue: 'Could not split the bill' }), message: e.message }),
  });

  if (!boqs.length) return null;
  const money = (v: string) => formatCurrency(Number(v), currency);
  const data = plan.data;
  const open = data?.totals.unpackaged_section_count ?? 0;
  const packageName = (id: string) => data?.packages.find((p) => p.package_id === id)?.name ?? id;
  const issues = (rules.data?.results ?? []).filter((r) => !r.passed);

  return (
    <Card className="p-4" data-testid="procurement-plan">
      <div className="flex flex-wrap items-center gap-3">
        <Layers size={18} className="text-oe-blue" />
        <h2 className="text-base font-semibold text-content-primary">
          {t('tendering.plan_title', { defaultValue: 'Procurement plan' })}
        </h2>
        {boqs.length > 1 && (
          <select
            aria-label={t('tendering.plan_boq', { defaultValue: 'Bill of quantities' })}
            className="h-8 rounded-lg border border-border-light bg-surface-primary px-2 text-sm"
            value={boqId}
            onChange={(e) => setPicked(e.target.value)}
          >
            {boqs.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
        )}
        <div className="ml-auto">
          <Button
            variant="primary"
            size="sm"
            loading={split.isPending}
            disabled={open === 0 || split.isPending}
            onClick={() => split.mutate()}
          >
            {t('tendering.plan_split', { defaultValue: 'Split into packages' })}
          </Button>
        </div>
      </div>

      {plan.isLoading && <p className="mt-3 text-sm text-content-tertiary">{t('common.loading', { defaultValue: 'Loading...' })}</p>}
      {plan.isError && (
        <p className="mt-3 text-sm text-semantic-error">{t('tendering.plan_error', { defaultValue: 'The plan could not be loaded.' })}</p>
      )}
      {data && data.sections.length === 0 && (
        <p className="mt-3 text-sm text-content-tertiary">
          {t('tendering.plan_empty', { defaultValue: 'This bill has no priced trades yet.' })}
        </p>
      )}
      {data && data.sections.length > 0 && (
        <>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-xs text-content-tertiary">
                  <th className="py-1 pr-3">{t('tendering.plan_col_trade', { defaultValue: 'Trade' })}</th>
                  <th className="py-1 pr-3 text-right">{t('tendering.plan_col_lines', { defaultValue: 'Lines' })}</th>
                  <th className="py-1 pr-3 text-right">{t('tendering.plan_col_budget', { defaultValue: 'Budget' })}</th>
                  <th className="py-1 pr-3">{t('tendering.plan_col_state', { defaultValue: 'State' })}</th>
                  <th className="py-1">{t('tendering.plan_col_packages', { defaultValue: 'Packages' })}</th>
                </tr>
              </thead>
              <tbody>
                {data.sections.map((s) => (
                  <tr key={s.section_id} className="border-t border-border-light">
                    <td className="py-1.5 pr-3">
                      <span className="font-mono text-xs text-content-tertiary">{s.ordinal}</span> {s.description}
                    </td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">
                      {s.covered_line_count}/{s.line_count}
                    </td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{money(s.budget)}</td>
                    <td className="py-1.5 pr-3">
                      <Badge variant={STATE_VARIANT[s.state]} size="sm">
                        {t(`tendering.plan_state_${s.state}`, {
                          defaultValue: {
                            unpackaged: 'Not packaged',
                            partial: 'Partly packaged',
                            out_to_tender: 'Out to tender',
                            awarded: 'Awarded',
                          }[s.state],
                        })}
                      </Badge>
                    </td>
                    <td className="py-1.5">
                      {s.package_ids.map((id) => (
                        <button
                          key={id}
                          type="button"
                          className="mr-2 text-oe-blue hover:underline"
                          onClick={() => onOpenPackage(id)}
                        >
                          {packageName(id)}
                        </button>
                      ))}
                    </td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr className="border-t border-border-light font-medium">
                  <td className="py-1.5 pr-3">{t('tendering.plan_total', { defaultValue: 'Bill total' })}</td>
                  <td />
                  <td className="py-1.5 pr-3 text-right tabular-nums">{money(data.totals.budget)}</td>
                  <td colSpan={2} className="py-1.5 text-xs text-content-tertiary">
                    {t('tendering.plan_awarded_vs_budget', {
                      defaultValue: 'Awarded {{awarded}} against a budget of {{budget}}',
                      awarded: money(data.totals.awarded_total),
                      budget: money(data.totals.awarded_budget),
                    })}
                  </td>
                </tr>
              </tfoot>
            </table>
          </div>
          {issues.length > 0 && (
            <ul className="mt-3 space-y-1 text-xs text-semantic-warning" data-testid="plan-issues">
              {issues.map((r, i) => (
                <li key={`${r.rule_id}-${r.element_ref}-${i}`}>{r.message}</li>
              ))}
            </ul>
          )}
        </>
      )}
    </Card>
  );
}
