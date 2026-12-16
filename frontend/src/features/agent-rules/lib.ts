// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Pure helpers for the rule builder: plain-language summaries and the client-side checks that
// mirror the server's, so the builder can point at a problem before the round trip.
import { fmtList } from '@/shared/lib/formatters';

/** Day, month, year and time of day, written in the language and calendar the reader picked. */
export const DATE_TIME: Intl.DateTimeFormatOptions = {
  day: '2-digit',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
};
import type { ActionDef, Catalog, Condition, Definition, FieldType, OperatorDef, SourceDef } from './api';

export const OP_LABEL: Record<string, string> = {
  eq: 'is',
  ne: 'is not',
  gt: 'is more than',
  gte: 'is at least',
  lt: 'is less than',
  lte: 'is at most',
  contains: 'contains',
  not_contains: 'does not contain',
  in: 'is one of',
  not_in: 'is not one of',
  is_empty: 'is empty',
  is_not_empty: 'is not empty',
  is_true: 'is yes',
  is_false: 'is no',
};

const PLACEHOLDER = /\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}/g;
const COMMON_FIELDS = ['id', 'label', 'link'];

export function operatorsFor(catalog: Catalog, type: FieldType): OperatorDef[] {
  return catalog.operators.filter((o) => o.types.includes(type));
}

export function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '';
  if (Array.isArray(value)) return value.join(', ');
  if (typeof value === 'boolean') return value ? 'yes' : 'no';
  return String(value);
}

export function describeCondition(c: Condition, source: SourceDef | undefined): string {
  const field = source?.fields.find((f) => f.key === c.field)?.label ?? c.field;
  const op = OP_LABEL[c.op] ?? c.op;
  const v = formatValue(c.value);
  return v ? `${field} ${op} ${v}` : `${field} ${op}`;
}

const DOW = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];

/** A five-field cron in words, for the common shapes; anything else is shown as written. */
export function describeCron(cron: string | null | undefined): string {
  const parts = (cron ?? '').trim().split(/\s+/);
  if (parts.length !== 5) return cron ?? '';
  const [min = '', hour = '', dom, mon, dow = ''] = parts;
  if (!/^\d+$/.test(min) || !/^\d+$/.test(hour) || dom !== '*' || mon !== '*') return cron ?? '';
  const time = `${hour.padStart(2, '0')}:${min.padStart(2, '0')}`;
  if (dow === '*') return `Every day at ${time}`;
  if (dow === '1-5') return `Weekdays at ${time}`;
  if (/^[0-6]$/.test(dow)) return `Every ${DOW[Number(dow)]} at ${time}`;
  return cron ?? '';
}

export function describeTrigger(d: Definition): string {
  if (d.trigger.type === 'schedule') return describeCron(d.trigger.cron);
  if (d.trigger.type === 'event') return `When ${String(d.trigger.event ?? '').replace(/[._]/g, ' ')}`;
  return 'When you press Run';
}

export interface Problem { path: string; message: string }

/** Client-side mirror of the server's definition checks (the server stays authoritative). */
export function checkDefinition(d: Definition, catalog: Catalog): Problem[] {
  const problems: Problem[] = [];
  const source = catalog.sources.find((s) => s.key === d.source);
  if (!source) return [{ path: 'source', message: 'Choose what the rule watches.' }];
  if (d.trigger.type === 'schedule' && (d.trigger.cron ?? '').trim().split(/\s+/).length !== 5)
    problems.push({ path: 'trigger.cron', message: 'Give a five-field schedule, e.g. 0 7 * * 1-5.' });
  if (d.trigger.type === 'event' && !source.events.includes(String(d.trigger.event ?? '')))
    problems.push({ path: 'trigger.event', message: `Pick an event that changes ${source.label.toLowerCase()}.` });
  d.conditions.forEach((c, i) => {
    const f = source.fields.find((x) => x.key === c.field);
    if (!f) return problems.push({ path: `conditions.${i}.field`, message: 'Choose a field.' });
    const op = catalog.operators.find((o) => o.op === c.op);
    if (!op || !op.types.includes(f.type)) return problems.push({ path: `conditions.${i}.op`, message: 'Choose a comparison.' });
    if (op.needs_value && (c.value === undefined || c.value === '' || (Array.isArray(c.value) && !c.value.length)))
      problems.push({ path: `conditions.${i}.value`, message: 'Give a value.' });
    if (op.needs_value && f.type === 'number' && !Array.isArray(c.value) && Number.isNaN(Number(c.value)))
      problems.push({ path: `conditions.${i}.value`, message: 'Give a number.' });
  });
  if (!d.actions.length) problems.push({ path: 'actions', message: 'Add at least one action.' });
  const allowed = new Set([...source.fields.map((f) => f.key), ...COMMON_FIELDS]);
  d.actions.forEach((a, i) => {
    const spec: ActionDef | undefined = catalog.actions.find((x) => x.tool === a.tool);
    if (!spec) return problems.push({ path: `actions.${i}.tool`, message: 'Choose an action.' });
    if (spec.sources.length && !spec.sources.includes(source.key))
      problems.push({ path: `actions.${i}.tool`, message: `${spec.label} only works on ${fmtList(spec.sources)}.` });
    for (const key of spec.required)
      if (!String(a.args[key] ?? '').trim()) problems.push({ path: `actions.${i}.args.${key}`, message: 'Required.' });
    for (const [key, val] of Object.entries(a.args)) {
      if (typeof val !== 'string') continue;
      for (const m of val.matchAll(PLACEHOLDER))
        if (!allowed.has(m[1] ?? ''))
          problems.push({ path: `actions.${i}.args.${key}`, message: `{{${m[1]}}} is not a field of ${source.label}.` });
    }
  });
  return problems;
}

/** Fill {{field}} placeholders with sample values, for the live preview under each action. */
export function renderTemplate(text: string, sample: Record<string, unknown>): string {
  return text.replace(PLACEHOLDER, (_m, key: string) => formatValue(sample[key]) || `{{${key}}}`);
}

/** Switching the source keeps only conditions and placeholders the new source understands. */
export function retargetDefinition(d: Definition, catalog: Catalog, sourceKey: string): Definition {
  const source = catalog.sources.find((s) => s.key === sourceKey);
  if (!source) return d;
  const keys = new Set(source.fields.map((f) => f.key));
  return {
    ...d,
    source: sourceKey,
    trigger: d.trigger.type === 'event' ? { type: 'manual' } : d.trigger,
    conditions: d.conditions.filter((c) => keys.has(c.field)),
    actions: d.actions.filter((a) => {
      const spec = catalog.actions.find((x) => x.tool === a.tool);
      return !spec?.sources.length || spec.sources.includes(sourceKey);
    }),
  };
}

export function runHeadline(r: { mode: string; status: string; matched: number; proposed: number; skipped: number }): string {
  if (r.status === 'refused') return 'Refused';
  if (r.status === 'failed') return 'Failed';
  const verb = r.mode === 'dry_run' ? 'would propose' : 'proposed';
  const extra = r.skipped ? `, ${r.skipped} already proposed` : '';
  return `${r.matched} matched, ${r.proposed} ${verb}${extra}`;
}
