// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Words for what the server reports about a payment breakdown. It sends a key
// and figures; an unknown key falls back to the server's English sentence.

import type { TFunction } from 'i18next';

import { getErrorMessage } from '@/shared/lib/api';
import { getNumberLocale } from '@/stores/usePreferencesStore';
import { apiErrorCode } from './billingModeErrors';
import type { BreakdownFinding, BreakdownProblem } from './sovBreakdownApi';

const MONEY_PARAMS = new Set(['before', 'after', 'scheduled', 'contract_sum', 'difference']);

/** Figures arrive as plain decimals; the reader sees them in their own notation. */
function readable(params: Record<string, string>): Record<string, string> {
  return Object.fromEntries(
    Object.entries(params).map(([key, value]) => {
      const figure = MONEY_PARAMS.has(key) ? Number(value) : NaN;
      if (!Number.isFinite(figure)) return [key, value];
      return [key, figure.toLocaleString(getNumberLocale(), { maximumFractionDigits: 4 })];
    }),
  );
}

export function findingText(t: TFunction, finding: BreakdownFinding): string {
  const p = readable(finding.params);
  switch (finding.key) {
    case 'shares':
      return t('contracts.breakdown_f_shares', {
        ...p,
        defaultValue: 'Position {{ordinal}}: its shares on {{lines}} do not make up the whole position.',
      });
    case 'linked_twice':
      return t('contracts.breakdown_f_linked_twice', {
        ...p,
        defaultValue: 'Position {{ordinal}} is linked in full to several lines ({{lines}}), so its progress is billed more than once.',
      });
    case 'no_weight':
      return t('contracts.breakdown_f_no_weight', {
        ...p,
        defaultValue: 'Line {{line}} covers several positions without a price, so their progress cannot be weighted.',
      });
    case 'bad_target':
      return t('contracts.breakdown_f_bad_target', {
        ...p,
        defaultValue: 'Position {{ordinal}} on line {{line}} cannot be used: it is missing, a heading, or listed twice.',
      });
    case 'no_value':
      return t('contracts.breakdown_f_no_value', {
        ...p,
        defaultValue: 'New line {{line}} has no value. Enter one or add priced positions.',
      });
    case 'changed':
      return t('contracts.breakdown_f_changed', {
        ...p,
        defaultValue: 'Position {{ordinal}} was worth {{before}} when it was mapped and is worth {{after}} now. Check and apply again to update the weights.',
      });
    case 'difference':
      return t('contracts.breakdown_f_difference', {
        ...p,
        defaultValue: 'The payment lines add up to {{scheduled}}, the contract sum is {{contract_sum}}: difference {{difference}}.',
      });
    case 'billed':
      return t('contracts.breakdown_f_billed', {
        ...p,
        defaultValue: 'Line {{line}} is already billed on {{claims}}. Those claims keep their figures; the next claim uses the new mapping.',
      });
    case 'pending':
      return t('contracts.breakdown_f_pending', {
        ...p,
        defaultValue: 'Not mapped yet: payment lines {{lines}}, BOQ positions {{positions}}.',
      });
    default:
      return finding.message;
  }
}

export function problemText(t: TFunction, problem: BreakdownProblem): string {
  const value = problem.params.value ?? '';
  const words = (() => {
    switch (problem.key) {
      case 'no_header':
        return t('contracts.breakdown_p_no_header', {
          defaultValue: 'No column headings found. Export the table to see the expected columns.',
        });
      case 'no_line_code':
        return t('contracts.breakdown_p_no_line_code', { defaultValue: 'The payment line has no code.' });
      case 'number_unclear':
        return t('contracts.breakdown_p_number_unclear', {
          value,
          defaultValue: 'The number {{value}} cannot be read clearly.',
        });
      case 'two_shares':
        return t('contracts.breakdown_p_two_shares', {
          defaultValue: 'Give a percent or an amount, not both.',
        });
      case 'two_values':
        return t('contracts.breakdown_p_two_values', {
          value,
          defaultValue: 'New line {{value}} has two different values.',
        });
      case 'line_unknown':
        return t('contracts.breakdown_p_line_unknown', {
          value,
          defaultValue: 'The contract has no line {{value}}, and a signed contract takes no new lines.',
        });
      case 'position_unknown':
      case 'position_twice':
        return t('contracts.breakdown_p_position', {
          value,
          defaultValue: 'Position {{value}} is missing from the BOQ or occurs in it more than once.',
        });
      default:
        return `${problem.key} ${value}`.trim();
    }
  })();
  return t('contracts.breakdown_p_row', { row: problem.row, text: words, defaultValue: 'Row {{row}}: {{text}}' });
}

export function breakdownErrorText(t: TFunction, err: unknown): string {
  switch (apiErrorCode(err)) {
    case 'breakdown_preview_stale':
      return t('contracts.breakdown_e_stale', {
        defaultValue: 'The contract or the BOQ changed in the meantime. Check again before applying.',
      });
    case 'breakdown_file_unreadable':
      return t('contracts.breakdown_e_file', {
        defaultValue: 'This file cannot be read. Use an xlsx or csv table up to 10 MB.',
      });
    default:
      return getErrorMessage(err);
  }
}
