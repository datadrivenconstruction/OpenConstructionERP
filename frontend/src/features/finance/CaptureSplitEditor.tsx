// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQueries, useQuery } from '@tanstack/react-query';
import { AlertTriangle, Plus, X } from 'lucide-react';
import { projectsApi } from '@/features/projects/api';
import { apiGet } from '@/shared/lib/api';
import { isDecimalString, subtractDecimalStrings, sumDecimalStrings } from '@/shared/lib/exactDecimal';
import { Button } from '@/shared/ui/Button';
import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';
import { COST_TYPES, costTypeLabel } from './costTypes';

/** One line of a received document and where it is booked. Blank fields follow the invoice. */
export interface SplitLine {
  key: number;
  description: string;
  amount: string;
  project_id: string;
  cost_code: string;
  cost_type: string;
  ledger_account_code: string;
  /** Quantity and rate as read, kept while the amount is unchanged. */
  read?: { quantity: string; unit_rate: string; amount: string };
}

interface Account {
  account_code: string;
  name: string;
  account_type: string;
}

const text = (value: unknown): string => (value == null ? '' : String(value));

let nextKey = 0;
const blankLine = (amount = ''): SplitLine => ({
  key: ++nextKey,
  description: '',
  amount,
  project_id: '',
  cost_code: '',
  cost_type: '',
  ledger_account_code: '',
});

export function toSplitLines(items: readonly Record<string, unknown>[] | null | undefined): SplitLine[] {
  return (items ?? []).map((item) => ({
    ...blankLine(text(item.amount)),
    description: text(item.description),
    project_id: text(item.project_id),
    cost_code: text(item.cost_code),
    cost_type: text(item.cost_type),
    ledger_account_code: text(item.ledger_account_code),
    read: { quantity: text(item.quantity) || '1', unit_rate: text(item.unit_rate) || '0', amount: text(item.amount) },
  }));
}

/** What is still to be allocated, exactly; null while an amount is not a number. */
export function unallocated(net: string, lines: readonly SplitLine[]): string | null {
  const total = sumDecimalStrings(lines.map((l) => l.amount.trim() || '0'));
  return total == null || !isDecimalString(net) ? null : subtractDecimalStrings(net, total);
}

export function isZero(value: string | null): boolean {
  return value != null && /^-?0*(\.0*)?$/.test(value);
}

/** Whether two amounts are the same number, so that 100 and 100.00 are not a change. */
function equalAmounts(a: string, b: string): boolean {
  return isDecimalString(a) && isDecimalString(b) && isZero(subtractDecimalStrings(a, b));
}

export function splitPayload(lines: readonly SplitLine[]): Record<string, unknown>[] {
  return lines.map((l) => {
    const typed = l.amount.trim() || '0';
    const same = l.read && (l.read.amount === typed || equalAmounts(l.read.amount, typed));
    const amount = same ? l.read?.amount : typed;
    return {
      description: l.description.trim(),
      quantity: same ? l.read?.quantity : '1',
      unit_rate: same ? l.read?.unit_rate : amount,
      amount,
      project_id: l.project_id || null,
      cost_code: l.cost_code.trim() || null,
      cost_type: l.cost_type || null,
      ledger_account_code: l.ledger_account_code || null,
    };
  });
}

/**
 * Books one received document over several lines, each with its own project,
 * cost code, cost type and ledger account. The lines must add up to the net
 * exactly before they can be saved.
 */
export function CaptureSplitEditor({
  items,
  net,
  currency,
  projectId,
  editable,
  saving,
  onSave,
  onDirtyChange,
}: {
  items: readonly Record<string, unknown>[];
  net: string;
  currency: string;
  /** The project a line without one is booked to. */
  projectId: string;
  editable: boolean;
  saving: boolean;
  onSave: (lines: Record<string, unknown>[]) => void;
  onDirtyChange?: (dirty: boolean) => void;
}) {
  const { t } = useTranslation();
  const stored = JSON.stringify(items ?? []);
  const [lines, setLines] = useState<SplitLine[]>(() => toSplitLines(items));
  useEffect(() => setLines(toSplitLines(JSON.parse(stored) as Record<string, unknown>[])), [stored]);
  // Compared with what is stored: lines changed back are not a change left to save.
  const dirty = JSON.stringify(splitPayload(lines)) !== JSON.stringify(splitPayload(toSplitLines(items)));
  useEffect(() => onDirtyChange?.(dirty), [dirty, onDirtyChange]);

  const change = (next: SplitLine[]) => setLines(next);
  const patch = (key: number, part: Partial<SplitLine>) =>
    change(lines.map((l) => (l.key === key ? { ...l, ...part } : l)));

  const { data: projects = [] } = useQuery({ queryKey: ['projects'], queryFn: projectsApi.list });
  const used = useMemo(
    () => Array.from(new Set(lines.map((l) => l.project_id || projectId).filter(Boolean))),
    [lines, projectId],
  );
  const accountQueries = useQueries({
    queries: used.map((id) => ({
      queryKey: ['finance-gl-accounts', id],
      queryFn: () =>
        apiGet<{ items: Account[] }>(`/v1/finance/gaap/accounts?project_id=${encodeURIComponent(id)}&active_only=true`),
    })),
  });
  const costLineQueries = useQueries({
    queries: used.map((id) => ({
      queryKey: ['finance-inbox-cost-lines', id],
      queryFn: () =>
        apiGet<{ id: string; code: string; description: string }[]>(
          `/v1/costmodel/projects/${id}/spine/lines/?limit=200`,
        ),
      retry: false,
    })),
  });

  const rest = unallocated(net, lines);
  const balanced = lines.length === 0 || isZero(rest);
  const withoutAccount = lines.filter((l) => !l.ledger_account_code).length;
  const labels = {
    description: t('finance.line_description', { defaultValue: 'Description' }),
    project: t('finance.split_project', { defaultValue: 'Project' }),
    costCode: t('finance.split_cost_code', { defaultValue: 'Cost code' }),
    costType: t('finance.line_cost_type', { defaultValue: 'Cost type' }),
    account: t('finance.line_ledger_account', { defaultValue: 'Ledger account' }),
    amount: t('finance.line_net', { defaultValue: 'Net' }),
  };

  return (
    <section data-testid="capture-split">
      <h4 className="oe-card-title mb-1">{t('finance.split_title', { defaultValue: 'Lines and allocation' })}</h4>
      <p className="mb-2 text-xs text-content-secondary">
        {t('finance.split_hint', {
          defaultValue:
            'Split one document, such as a card statement, over projects, cost codes and cost types. A blank field follows the booking of the invoice. Each project receives its own payable with only its lines.',
        })}
      </p>
      {lines.length > 0 && (
        <div className="overflow-x-auto">
          <table className="oe-table oe-table-compact min-w-[860px]">
            <thead>
              <tr>
                <th>{labels.description}</th>
                <th>{labels.project}</th>
                <th>{labels.costCode}</th>
                <th>{labels.costType}</th>
                <th>{labels.account}</th>
                <th className="text-right">{labels.amount}</th>
                <th className="w-8" />
              </tr>
            </thead>
            <tbody>
              {lines.map((line, index) => {
                const at = used.indexOf(line.project_id || projectId);
                const accounts = (accountQueries[at]?.data?.items ?? []).filter((a) => a.account_type === 'expense');
                const costLines = costLineQueries[at]?.data;
                const listId = `split-cost-lines-${line.key}`;
                return (
                  <tr key={line.key} className="align-top" data-testid="split-line">
                    <td>
                      <input
                        className="oe-input w-full"
                        aria-label={labels.description}
                        disabled={!editable}
                        maxLength={500}
                        value={line.description}
                        onChange={(e) => patch(line.key, { description: e.target.value })}
                      />
                    </td>
                    <td>
                      <select
                        className="oe-input oe-select w-full"
                        aria-label={labels.project}
                        disabled={!editable}
                        value={line.project_id}
                        // Accounts and cost codes belong to a project, so they do not travel.
                        onChange={(e) =>
                          patch(line.key, { project_id: e.target.value, cost_code: '', ledger_account_code: '' })
                        }
                      >
                        <option value="">{t('finance.split_same_project', { defaultValue: 'As the invoice' })}</option>
                        {projects.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.name}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <input
                        className="oe-input w-full"
                        aria-label={labels.costCode}
                        disabled={!editable}
                        list={listId}
                        maxLength={100}
                        value={line.cost_code}
                        onChange={(e) => patch(line.key, { cost_code: e.target.value })}
                      />
                      <datalist id={listId}>
                        {(Array.isArray(costLines) ? costLines : []).map((c) => (
                          <option key={c.id} value={c.code}>
                            {c.description}
                          </option>
                        ))}
                      </datalist>
                    </td>
                    <td>
                      <select
                        className="oe-input oe-select w-full"
                        aria-label={labels.costType}
                        disabled={!editable}
                        value={line.cost_type}
                        onChange={(e) => patch(line.key, { cost_type: e.target.value })}
                      >
                        <option value="">{t('finance.line_no_cost_type', { defaultValue: 'Not set' })}</option>
                        {COST_TYPES.map((type) => (
                          <option key={type} value={type}>
                            {costTypeLabel(t, type)}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <select
                        className="oe-input oe-select w-full"
                        aria-label={labels.account}
                        disabled={!editable}
                        value={line.ledger_account_code}
                        onChange={(e) => patch(line.key, { ledger_account_code: e.target.value })}
                      >
                        <option value="">{t('finance.line_no_account', { defaultValue: 'No ledger account' })}</option>
                        {line.ledger_account_code &&
                          !accounts.some((a) => a.account_code === line.ledger_account_code) && (
                            <option value={line.ledger_account_code}>{line.ledger_account_code}</option>
                          )}
                        {accounts.map((a) => (
                          <option key={a.account_code} value={a.account_code}>
                            {a.account_code} - {a.name}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <input
                        type="number"
                        step="any"
                        className="oe-input w-28 text-right tabular-nums"
                        aria-label={labels.amount}
                        disabled={!editable}
                        value={line.amount}
                        onChange={(e) => patch(line.key, { amount: e.target.value })}
                      />
                    </td>
                    <td>
                      {editable && (
                        <button
                          type="button"
                          className="flex h-9 w-8 items-center justify-center rounded-lg text-content-tertiary hover:bg-surface-secondary hover:text-semantic-error"
                          aria-label={t('finance.line_remove', { defaultValue: 'Remove line {{n}}', n: index + 1 })}
                          onClick={() => change(lines.filter((l) => l.key !== line.key))}
                        >
                          <X size={14} />
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {lines.length > 0 && withoutAccount > 0 && (
        <p className="mt-2 flex items-center gap-1.5 text-xs text-semantic-warning" data-testid="split-no-account">
          <AlertTriangle size={14} className="shrink-0" />
          {t('finance.split_lines_without_account', {
            defaultValue: 'Lines without a ledger account: {{n}}. They go to the expense account of the invoice.',
            n: withoutAccount,
          })}
        </p>
      )}
      {lines.length > 0 && (
        <p
          className={`mt-2 text-sm ${balanced ? 'text-content-secondary' : 'text-semantic-error'}`}
          role={balanced ? undefined : 'alert'}
          data-testid="split-rest"
        >
          {t('finance.split_unallocated', { defaultValue: 'Still to allocate' })}{' '}
          <MoneyDisplay amount={rest} currency={currency || undefined} />
        </p>
      )}
      {editable && (
        <div className="mt-2 flex flex-wrap gap-2">
          <Button
            variant="secondary"
            size="sm"
            // The new line takes what is left, so the last one closes the split.
            onClick={() => change([...lines, blankLine(rest != null && !isZero(rest) ? rest : '')])}
          >
            <Plus size={14} />
            {t('finance.line_add', { defaultValue: 'Add line' })}
          </Button>
          <Button
            size="sm"
            disabled={!dirty || !balanced}
            loading={saving}
            onClick={() => onSave(splitPayload(lines))}
            data-testid="split-save"
          >
            {t('finance.split_save', { defaultValue: 'Save lines' })}
          </Button>
        </div>
      )}
    </section>
  );
}
