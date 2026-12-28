// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import type { BadgeVariant } from '@/shared/ui';
import { normalizeDecimalSeparators } from '@/shared/lib/parseDecimal';
import type { BaseCode, ChargeLine, LineStatus, Method, Rule, RuleContent, RuleState } from './api';

export const STATE_VARIANT: Record<RuleState, BadgeVariant> = {
  in_force: 'success',
  upcoming: 'blue',
  unreviewed: 'warning',
  expired: 'error',
  replaced: 'neutral',
  withdrawn: 'neutral',
};

export const STATUS_VARIANT: Record<LineStatus, BadgeVariant> = {
  reviewed: 'success',
  exempt: 'success',
  provisional: 'warning',
  missing: 'warning',
  expired: 'warning',
  place_incomplete: 'warning',
  conflict: 'error',
  incomplete: 'error',
  base_missing: 'warning',
  currency: 'error',
};

/** Findings of the server that block the review of a version. */
export const BLOCKING_ISSUES = new Set([
  'local_charges.source_required',
  'local_charges.method_required',
  'local_charges.brackets_gap',
  'local_charges.overlap',
]);

export const isSettled = (status: LineStatus) => status === 'reviewed' || status === 'exempt';

/** Whether claiming an exemption changes the line: the server reads the list of a usable reviewed rule only. */
export const canClaimExemption = (line: ChargeLine) =>
  line.reviewed === true && line.status !== 'currency' && line.status !== 'incomplete';

/** Whether the method, or the lack of one, leaves room for brackets. */
export const hasBrackets = (method: Method | '') => method === '' || method === 'whole_base' || method === 'marginal';

/** The rule form as typed: every number is text until it is sent. */
export interface RuleForm {
  base: BaseCode;
  currency: string;
  method: Method | '';
  rate_pct: string;
  fixed_amount: string;
  brackets: { up_to: string; rate_pct: string }[];
  exempt_amount: string;
  minimum: string;
  maximum: string;
  exemptions: string;
  valid_from: string;
  valid_until: string;
  source_title: string;
  source_article: string;
  source_url: string;
  notes: string;
}

/** "5.000000" as "5"; the server stores more places than anyone typed. */
export function trimDecimal(value: string | null | undefined): string {
  if (!value) return '';
  return value.includes('.') ? value.replace(/0+$/, '').replace(/\.$/, '') : value;
}

/** A typed number as an exact dot-decimal string, null when empty, undefined when it is not one. */
export function exactDecimal(raw: string): string | null | undefined {
  const text = normalizeDecimalSeparators(raw);
  if (text === '') return null;
  return /^\d+(\.\d+)?$/.test(text) ? text : undefined;
}

export function emptyForm(currency: string): RuleForm {
  return {
    base: 'construction_cost',
    currency,
    method: '',
    rate_pct: '',
    fixed_amount: '',
    brackets: [
      { up_to: '', rate_pct: '' },
      { up_to: '', rate_pct: '' },
    ],
    exempt_amount: '',
    minimum: '',
    maximum: '',
    exemptions: '',
    valid_from: '',
    valid_until: '',
    source_title: '',
    source_article: '',
    source_url: '',
    notes: '',
  };
}

export function formFromRule(rule: Rule): RuleForm {
  return {
    ...emptyForm(rule.currency),
    base: rule.base,
    method: rule.method ?? '',
    rate_pct: trimDecimal(rule.rate_pct),
    fixed_amount: trimDecimal(rule.fixed_amount),
    ...(rule.brackets.length
      ? { brackets: rule.brackets.map((b) => ({ up_to: trimDecimal(b.up_to), rate_pct: trimDecimal(b.rate_pct) })) }
      : {}),
    exempt_amount: trimDecimal(rule.exempt_amount),
    minimum: trimDecimal(rule.minimum),
    maximum: trimDecimal(rule.maximum),
    exemptions: rule.exemptions.join('\n'),
    valid_from: rule.valid_from,
    valid_until: rule.valid_until ?? '',
    source_title: rule.source_title,
    source_article: rule.source_article,
    source_url: rule.source_url,
    notes: rule.notes,
  };
}

/**
 * The content to send and the fields that cannot be sent as typed. Only the
 * figures of the chosen method go out. A rule may stay incomplete: the server
 * reports what is missing and refuses the review, not the saving.
 */
export function toContent(form: RuleForm): { content: RuleContent; invalid: Set<string> } {
  const invalid = new Set<string>();
  const num = (field: string, raw: string): string | null => {
    const value = exactDecimal(raw);
    if (value === undefined) invalid.add(field);
    return value ?? null;
  };
  const fixed = form.method === 'fixed';
  const content: RuleContent = {
    base: form.base,
    currency: form.currency.trim().toUpperCase(),
    method: form.method || null,
    rate_pct: form.method === 'flat' ? num('rate_pct', form.rate_pct) : null,
    fixed_amount: fixed ? num('fixed_amount', form.fixed_amount) : null,
    brackets: hasBrackets(form.method)
      ? form.brackets
          .map((b, i) => ({ up_to: num(`up_to_${i}`, b.up_to), rate_pct: num(`bracket_rate_${i}`, b.rate_pct) }))
          .filter((b) => form.method !== '' || b.up_to !== null || b.rate_pct !== null)
      : [],
    exempt_amount: fixed ? null : num('exempt_amount', form.exempt_amount),
    minimum: fixed ? null : num('minimum', form.minimum),
    maximum: fixed ? null : num('maximum', form.maximum),
    exemptions: form.exemptions.split('\n').map((line) => line.trim()).filter(Boolean),
    valid_from: form.valid_from,
    valid_until: form.valid_until || null,
    source_title: form.source_title.trim(),
    source_article: form.source_article.trim(),
    source_url: form.source_url.trim(),
    notes: form.notes.trim(),
  };
  if (!/^[A-Z]{3}$/.test(content.currency)) invalid.add('currency');
  if (!content.valid_from) invalid.add('valid_from');
  if (content.valid_until && content.valid_until < content.valid_from) invalid.add('valid_until');
  if (content.source_url && !/^https?:\/\//i.test(content.source_url)) invalid.add('source_url');
  if (content.minimum && content.maximum && Number(content.minimum) > Number(content.maximum)) invalid.add('maximum');
  return { content, invalid };
}

/** The amounts worth asking for: those any version of the country's rules is based on, in a fixed order. */
export function basesToAsk(used: readonly BaseCode[], order: readonly BaseCode[]): BaseCode[] {
  const wanted = order.filter((b) => used.includes(b));
  return wanted.length ? wanted : order.slice(0, 1);
}
