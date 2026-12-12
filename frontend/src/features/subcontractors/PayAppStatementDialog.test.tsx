// On-screen pay-app statement follows the UI language, not the host locale.
import { describe, it, expect, vi } from 'vitest';
import { render } from '@testing-library/react';
import type { PayAppStatement } from './api';
import type { StatementLabels } from './statementPrint';
import { formatAmount, formatPercent } from './statementPrint';

vi.mock('react-i18next', () => ({
  initReactI18next: { type: '3rdParty', init: () => {} },
  useTranslation: () => ({ t: (_k: string, o?: { defaultValue?: string }) => o?.defaultValue ?? _k, i18n: { language: 'de' } }),
}));

import { StatementBody } from './PayAppStatementDialog';

const labels: StatementLabels = {
  title: 'Progress statement',
  application: 'Application',
  period: 'Period',
  status: 'Status',
  scheduled_value: 'Scheduled value',
  previous: 'Previous',
  this_period: 'This period',
  total_completed: 'Completed',
  percent_complete: '% complete',
  retention: 'Retention',
  balance_to_finish: 'Balance',
  original_contract_sum: 'Original contract sum',
  change_orders: 'Change orders',
  contract_sum_to_date: 'Contract sum to date',
  completed_to_date: 'Total completed to date',
  retention_held: 'Retention held',
  previous_certified: 'Previously certified',
  current_due: 'Current payment due',
  total: 'Total',
};

const statement: PayAppStatement = {
  payment_application_id: 'pa-4',
  agreement_id: 'ag-1',
  application_number: 'PA-0004',
  status: 'submitted',
  period_start: '2026-11-01',
  period_end: '2026-11-30',
  currency: 'USD',
  override_reason: null,
  lines: [
    {
      work_package_id: 'c',
      name: 'Concrete <b>',
      scheduled_value: '60000.00',
      previous: '30000.00',
      this_period: '15000.00',
      this_period_percent: '25.00',
      total_completed: '45000.00',
      percent_complete: '75.00',
      retention: '4500.00',
      balance_to_finish: '15000.00',
    },
  ],
  summary: {
    original_contract_sum: '95000.00',
    change_orders: '5000.00',
    contract_sum_to_date: '100000.00',
    scheduled_total: '100000.00',
    previous_completed: '40000.00',
    this_period: '35000.00',
    completed_to_date: '75000.00',
    percent_complete: '75.00',
    retention_percent: '10',
    retention_held: '7500.00',
    previous_certified: '36000.00',
    current_due: '31500.00',
    balance_to_finish: '25000.00',
    previous_gross_billed: '40000.00',
    this_gross: '35000.00',
  },
  findings: [],
};

describe('StatementBody', () => {
  it('formats amounts and percent in the UI language (de)', () => {
    const { container } = render(<StatementBody statement={statement} labels={labels} />);
    const text = container.textContent ?? '';
    expect(text).toContain('95.000,00');
    expect(text).toContain('31.500,00');
    expect(text).toContain('75,0 %');
    expect(text).not.toContain('95,000.00');
  });

  it('handles zero, rounding and an unknown currency code', () => {
    expect(formatAmount('0', 'EUR', 'de')).toMatch(/^0,00\s€$/);
    expect(formatAmount('0.005', 'USD', 'en-US')).toBe('$0.01');
    expect(formatAmount('12.5', 'XX1', 'de')).toBe('12,50');
    expect(formatPercent('0', 'de')).toBe('0,0 %');
    expect(formatPercent('33.333', 'en-US')).toBe('33.33 %');
  });
});
