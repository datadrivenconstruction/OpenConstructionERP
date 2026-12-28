// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The budget of the bill by contract: what each request takes, what is taken
// twice, what is still open. The rows add up to the total of the bill.

import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { AlertTriangle, ChevronDown, ChevronRight } from 'lucide-react';
import { Card, ErrorState, SkeletonTable } from '@/shared/ui';
import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';
import { getErrorMessage } from '@/shared/lib/api';
import { subtractDecimalStrings } from '@/shared/lib/exactDecimal';
import { budgetQueryKey, fetchBudgetSplit, requestPath, type BudgetSplit } from './api';
import { useKindLabel } from './RequestDraftCard';

const isZero = (amount: string) => Number(amount) === 0;

export function BudgetSplitPanel({ boqId }: { boqId: string }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const query = useQuery({ queryKey: budgetQueryKey(boqId), queryFn: () => fetchBudgetSplit(boqId), enabled: open });
  const Icon = open ? ChevronDown : ChevronRight;
  return (
    <Card className="space-y-3">
      <button
        type="button"
        className="flex w-full items-center gap-2 text-start text-sm font-semibold text-content-primary"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <Icon size={16} aria-hidden className={open ? undefined : 'rtl:rotate-180'} />
        {t('rfq_workspace.budget_title', { defaultValue: 'Budget by contract' })}
      </button>
      {open &&
        (query.isLoading ? (
          <SkeletonTable rows={4} columns={3} />
        ) : query.data ? (
          <Split split={query.data} />
        ) : (
          <ErrorState title={getErrorMessage(query.error)} onRetry={() => query.refetch()} />
        ))}
    </Card>
  );
}

function Split({ split }: { split: BudgetSplit }) {
  const { t } = useTranslation();
  const kindLabel = useKindLabel();
  const nature = {
    purchase: t('bid_management.package_type_supply', { defaultValue: 'Supply' }),
    service: t('commitment.type.services', { defaultValue: 'Services' }),
    mixed: t('procurement_concept.tender_basis.mixed', { defaultValue: 'Mixed' }),
  };
  const money = (amount: string) => <MoneyDisplay amount={amount} currency={split.currency} />;
  const overlapTitle = t('rfq_workspace.budget_overlap', { defaultValue: 'Assigned more than once' });
  const openTitle = t('rfq_workspace.budget_open', { defaultValue: 'Not assigned yet' });
  const failed = (split.validation.results ?? []).filter((r) => !r.passed);

  return (
    <div className="space-y-3" data-testid="budget-split">
      {failed.length > 0 && (
        <ul className="space-y-1 text-xs text-semantic-warning">
          {failed.map((r, i) => (
            <li key={`${r.rule_id}-${i}`} className="flex items-start gap-1.5">
              <AlertTriangle size={12} className="mt-0.5 shrink-0" aria-hidden />
              {r.message}
            </li>
          ))}
        </ul>
      )}
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <tbody>
            {split.contracts.map((c) => (
              <tr key={c.request.id} className="border-b border-border-light">
                <td className="py-1.5 pe-3">
                  <Link className="text-oe-blue-text hover:underline" to={requestPath(c.request)}>
                    {c.request.title}
                  </Link>
                  <span className="block text-xs text-content-tertiary">{kindLabel(c.request.kind)}</span>
                </td>
                <td className="py-1.5 pe-3 text-content-secondary">{c.nature ? nature[c.nature] : ''}</td>
                <td className="py-1.5 text-end tabular-nums">
                  {money(c.amount)}
                  {!isZero(c.shared) && (
                    <span className="block text-xs text-semantic-warning">
                      {overlapTitle}: {money(c.shared)}
                    </span>
                  )}
                </td>
              </tr>
            ))}
            {!isZero(split.overlap) && <SumRow name={overlapTitle} value={money(subtractDecimalStrings('0', split.overlap) ?? '')} />}
            <SumRow name={openTitle} value={money(split.unassigned)} />
            {!isZero(split.not_requestable) && (
              <SumRow
                name={t('rfq_workspace.budget_deductions', { defaultValue: 'Deductions, not put out to tender' })}
                value={money(split.not_requestable)}
              />
            )}
            <SumRow strong name={t('boq.direct_cost', { defaultValue: 'Direct cost' })} value={money(split.direct_cost)} />
            {!isZero(split.markups_total) && (
              <SumRow name={t('boq.markups_title', { defaultValue: 'Markups & Overheads' })} value={money(split.markups_total)} />
            )}
            <SumRow strong name={t('boq.grand_total', { defaultValue: 'Grand total' })} value={money(split.grand_total)} />
          </tbody>
        </table>
      </div>
      <Shares title={overlapTitle} rows={split.overlaps} count={split.overlap_count} currency={split.currency} />
      <Shares title={openTitle} rows={split.open_lines} count={split.open_count} currency={split.currency} />
    </div>
  );
}

function SumRow({ name, value, strong = false }: { name: string; value: ReactNode; strong?: boolean }) {
  return (
    <tr className={strong ? 'font-semibold' : 'text-content-secondary'}>
      <td className="py-1 pe-3" colSpan={2}>
        {name}
      </td>
      <td className="py-1 text-end tabular-nums">{value}</td>
    </tr>
  );
}

function Shares({
  title,
  rows,
  count,
  currency,
}: {
  title: string;
  rows: BudgetSplit['overlaps'];
  count: number;
  currency: string;
}) {
  if (count === 0) return null;
  return (
    <details className="text-sm">
      <summary className="cursor-pointer text-content-secondary">
        {title} ({count})
      </summary>
      <ul className="mt-1 max-h-60 space-y-1 overflow-y-auto">
        {rows.map((r, i) => (
          <li key={`${r.position_id}-${r.name}-${i}`} className="flex flex-wrap justify-between gap-x-3">
            <span className="min-w-0">
              {r.ordinal} {r.name}
              {r.requests.map((q) => (
                <Link key={q.id} className="ms-2 text-xs text-oe-blue-text hover:underline" to={requestPath(q)}>
                  {q.title}
                </Link>
              ))}
            </span>
            <MoneyDisplay amount={r.amount} currency={currency} />
          </li>
        ))}
        {count > rows.length && <li className="text-content-tertiary">+{count - rows.length}</li>}
      </ul>
    </details>
  );
}
