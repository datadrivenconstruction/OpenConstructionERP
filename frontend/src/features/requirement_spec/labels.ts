// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Words for the codes the requirement specification API returns. Constraint
// operators, priorities and verification methods reuse the engineering brief's
// keys: they are the same requirement fields.

import type { BadgeVariant } from '@/shared/ui/Badge';

import type { Finding, Outcome, ReleaseState, ResolutionState, SourceStatus, SpecLine } from './api';

export type TFn = (key: string, options?: Record<string, unknown>) => string;

export const SOURCE_STATUS_TONE: Record<SourceStatus, BadgeVariant> = {
  registered: 'neutral',
  extracted: 'warning',
  reviewed: 'success',
  stale: 'warning',
  failed: 'error',
};

export const RELEASE_STATE_TONE: Record<ReleaseState, BadgeVariant> = {
  none: 'neutral',
  current: 'success',
  stale: 'warning',
};

export const OUTCOME_TONE: Record<Outcome | 'unverified', BadgeVariant> = {
  pass: 'success',
  fail: 'error',
  waived: 'neutral',
  pending: 'blue',
  unverified: 'neutral',
};

export const RESOLUTION_STATE_TONE: Record<ResolutionState, BadgeVariant> = {
  ambiguous: 'warning',
  suggested: 'blue',
  missing: 'error',
  not_applicable: 'neutral',
};

const human = (code: string) => code.replace(/_/g, ' ');

/** A requirement field by the engineering brief's label for it. */
export function fieldLabel(t: TFn, field: string): string {
  const key = field === 'constraint_type' ? 'constraint' : field === 'constraint_value' ? 'value' : field === 'verification_method' ? 'verification' : field;
  return t(`engineeringBrief.requirements.${key}`, { defaultValue: human(field) });
}

export function sourceStatusLabel(t: TFn, status: string): string {
  return t(`requirementSpec.source_status.${status}`, { defaultValue: human(status) });
}

export function outcomeLabel(t: TFn, outcome: string): string {
  return t(`requirementSpec.outcome.${outcome}`, { defaultValue: human(outcome) });
}

export function methodLabel(t: TFn, method: string): string {
  return method ? t(`engineering_brief.verification.${method}`, { defaultValue: human(method) }) : '';
}

export function constraintLabel(t: TFn, type: string): string {
  return t(`engineeringBrief.constraint.${type}`, { defaultValue: human(type) });
}

/** One requirement as an engineer reads it: "Wall · fire_rating  Minimum 90 min". */
export function requirementText(t: TFn, line: Pick<SpecLine, 'entity' | 'attribute' | 'constraint_type' | 'constraint_value' | 'unit'>): string {
  const value = [line.constraint_value, line.unit].filter(Boolean).join(' ');
  return `${line.entity} · ${line.attribute}  ${constraintLabel(t, line.constraint_type)}${value ? ` ${value}` : ''}`;
}

export function selectorText(t: TFn, kind: string, ref: string): string {
  const label = t(`requirementSpec.selector.${kind}`, { defaultValue: human(kind) });
  return kind === 'any' || !ref ? label : `${label}: ${ref}`;
}

/** A finding as a sentence; `ref` is the finding's reference already put into words by the caller. */
export function findingText(t: TFn, finding: Finding, ref: string = finding.ref): string {
  return t(`requirementSpec.finding.${finding.code}`, { defaultValue: human(finding.code), ref });
}

export function resolutionStateLabel(t: TFn, state: string): string {
  return t(`requirementSpec.resolution.state.${state}`, { defaultValue: human(state) });
}

/** Why a source row was not read, e.g. "value missing". */
export function rowProblemLabel(t: TFn, code: string): string {
  return t(`requirementSpec.row_problem.${code}`, { defaultValue: human(code) });
}
