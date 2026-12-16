// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The rule builder: a sentence read top to bottom.
 *
 *   WHEN <trigger>  LOOK AT <source>  WHERE <all|any> of <conditions>  PROPOSE <actions>
 *
 * Each block shows its plain-language reading beside the controls so the person always knows what
 * the rule will do. Action text can pull values from the matched record with {{field}} chips; the
 * preview under each field fills them from the last dry run's first match (or shows the token).
 */
import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { CalendarClock, Hand, ListFilter, Plus, Sparkles, Trash2, Zap } from 'lucide-react';
import type { Catalog, Condition, Definition, RuleAction, TriggerType } from './api';
import { OP_LABEL, describeCron, operatorsFor, renderTemplate, retargetDefinition, type Problem } from './lib';

const TRIGGERS: { id: TriggerType; icon: typeof Hand; label: [string, string] }[] = [
  { id: 'manual', icon: Hand, label: ['agent_rules.trigger.manual', 'On demand'] },
  { id: 'schedule', icon: CalendarClock, label: ['agent_rules.trigger.schedule', 'On a schedule'] },
  { id: 'event', icon: Zap, label: ['agent_rules.trigger.event', 'When something changes'] },
];
const CRON_PRESETS = ['0 7 * * 1-5', '0 8 * * *', '0 7 * * 1'];

const fieldCls =
  'h-9 rounded-lg border border-border-light bg-surface-primary px-2.5 text-sm text-content-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40';

function Step({ n, title, reading, children }: { n: number; title: string; reading?: string; children: React.ReactNode }) {
  return (
    <section className="relative rounded-2xl border border-border-light bg-surface-primary p-4 sm:p-5">
      <header className="mb-3 flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span
          aria-hidden
          className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-oe-blue/10 text-xs font-semibold text-oe-blue"
        >
          {n}
        </span>
        <h3 className="text-sm font-semibold text-content-primary">{title}</h3>
        {reading && <p className="min-w-0 text-xs text-content-tertiary">{reading}</p>}
      </header>
      {children}
    </section>
  );
}

function problemAt(problems: Problem[], path: string): string | undefined {
  return problems.find((p) => p.path === path)?.message;
}

function FieldError({ msg }: { msg?: string }) {
  if (!msg) return null;
  return (
    <p role="alert" className="mt-1 text-2xs text-semantic-error">
      {msg}
    </p>
  );
}

export interface RuleEditorProps {
  catalog: Catalog;
  value: Definition;
  onChange: (next: Definition) => void;
  problems: Problem[];
  /** Values of one matched record (from the last dry run) for live previews. */
  sample?: Record<string, unknown>;
}

export function RuleEditor({ catalog, value, onChange, problems, sample }: RuleEditorProps) {
  const { t } = useTranslation();
  const ids = useId();
  const source = catalog.sources.find((s) => s.key === value.source);
  const set = (patch: Partial<Definition>) => onChange({ ...value, ...patch });
  const setCondition = (i: number, patch: Partial<Condition>) =>
    set({ conditions: value.conditions.map((c, j) => (j === i ? { ...c, ...patch } : c)) });
  const setAction = (i: number, next: RuleAction) => set({ actions: value.actions.map((a, j) => (j === i ? next : a)) });
  const tokens = source ? source.fields.map((f) => f.key) : [];

  return (
    <div className="space-y-3">
      {/* 1. When */}
      <Step
        n={1}
        title={t('agent_rules.step.when', { defaultValue: 'When' })}
        reading={
          value.trigger.type === 'schedule'
            ? describeCron(value.trigger.cron)
            : value.trigger.type === 'event'
              ? t('agent_rules.reading.event', { defaultValue: 'Right after the change, for the changed record only' })
              : t('agent_rules.reading.manual', { defaultValue: 'Only when you press Run' })
        }
      >
        <div role="radiogroup" aria-label={t('agent_rules.step.when', { defaultValue: 'When' })} className="grid gap-2 sm:grid-cols-3">
          {TRIGGERS.map(({ id, icon: Icon, label }) => {
            const active = value.trigger.type === id;
            const disabled = id === 'event' && !source?.events.length;
            return (
              <button
                key={id}
                type="button"
                role="radio"
                aria-checked={active}
                disabled={disabled}
                title={disabled ? t('agent_rules.no_events', { defaultValue: 'This data has no change events yet; use a schedule.' }) : undefined}
                onClick={() =>
                  set({
                    trigger:
                      id === 'schedule'
                        ? { type: id, cron: value.trigger.cron || CRON_PRESETS[0] }
                        : id === 'event'
                          ? { type: id, event: source?.events[0] ?? null }
                          : { type: id },
                  })
                }
                className={clsx(
                  'flex items-center gap-2 rounded-xl border px-3 py-2.5 text-left text-sm transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40 disabled:cursor-not-allowed disabled:opacity-50',
                  active
                    ? 'border-oe-blue bg-oe-blue/5 text-content-primary'
                    : 'border-border-light text-content-secondary hover:border-border hover:bg-surface-secondary',
                )}
              >
                <Icon className={clsx('h-4 w-4 shrink-0', active ? 'text-oe-blue' : 'text-content-tertiary')} aria-hidden />
                {t(label[0], { defaultValue: label[1] })}
              </button>
            );
          })}
        </div>
        {value.trigger.type === 'schedule' && (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <label htmlFor={`${ids}-cron`} className="text-xs text-content-secondary">
              {t('agent_rules.cron', { defaultValue: 'Schedule (cron, UTC)' })}
            </label>
            <input
              id={`${ids}-cron`}
              className={clsx(fieldCls, 'w-40 font-mono')}
              value={value.trigger.cron ?? ''}
              onChange={(e) => set({ trigger: { ...value.trigger, cron: e.target.value } })}
              aria-invalid={!!problemAt(problems, 'trigger.cron')}
            />
            {CRON_PRESETS.map((c) => (
              <button
                key={c}
                type="button"
                onClick={() => set({ trigger: { ...value.trigger, cron: c } })}
                className="rounded-full border border-border-light px-2.5 py-1 text-2xs text-content-secondary hover:bg-surface-secondary focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40"
              >
                {describeCron(c)}
              </button>
            ))}
            <FieldError msg={problemAt(problems, 'trigger.cron')} />
          </div>
        )}
        {value.trigger.type === 'event' && source && (
          <div className="mt-3">
            <label htmlFor={`${ids}-event`} className="mr-2 text-xs text-content-secondary">
              {t('agent_rules.event', { defaultValue: 'Event' })}
            </label>
            <select
              id={`${ids}-event`}
              className={fieldCls}
              value={value.trigger.event ?? ''}
              onChange={(e) => set({ trigger: { type: 'event', event: e.target.value } })}
            >
              {source.events.map((ev) => (
                <option key={ev} value={ev}>
                  {ev}
                </option>
              ))}
            </select>
            <FieldError msg={problemAt(problems, 'trigger.event')} />
          </div>
        )}
      </Step>

      {/* 2. Look at */}
      <Step
        n={2}
        title={t('agent_rules.step.source', { defaultValue: 'Look at' })}
        reading={source ? t('agent_rules.reading.source', { defaultValue: '{{what}} in this project that you can see', what: source.label }) : undefined}
      >
        <div className="flex flex-wrap gap-2">
          {catalog.sources.map((s) => (
            <button
              key={s.key}
              type="button"
              aria-pressed={s.key === value.source}
              onClick={() => onChange(retargetDefinition(value, catalog, s.key))}
              className={clsx(
                'rounded-full border px-3 py-1.5 text-sm transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
                s.key === value.source
                  ? 'border-oe-blue bg-oe-blue text-white'
                  : 'border-border-light text-content-secondary hover:bg-surface-secondary',
              )}
            >
              {s.label}
            </button>
          ))}
        </div>
      </Step>

      {/* 3. Where */}
      <Step
        n={3}
        title={t('agent_rules.step.where', { defaultValue: 'Where' })}
        reading={
          value.conditions.length
            ? value.match === 'all'
              ? t('agent_rules.reading.all', { defaultValue: 'All conditions must hold' })
              : t('agent_rules.reading.any', { defaultValue: 'Any one condition is enough' })
            : t('agent_rules.reading.none', { defaultValue: 'No conditions: every record matches' })
        }
      >
        {value.conditions.length > 1 && (
          <div className="mb-3 inline-flex rounded-lg border border-border-light p-0.5" role="radiogroup" aria-label={t('agent_rules.match', { defaultValue: 'Match' })}>
            {(['all', 'any'] as const).map((m) => (
              <button
                key={m}
                type="button"
                role="radio"
                aria-checked={value.match === m}
                onClick={() => set({ match: m })}
                className={clsx(
                  'rounded-md px-3 py-1 text-xs font-medium focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
                  value.match === m ? 'bg-surface-secondary text-content-primary shadow-sm' : 'text-content-tertiary',
                )}
              >
                {m === 'all' ? t('agent_rules.match_all', { defaultValue: 'Match all' }) : t('agent_rules.match_any', { defaultValue: 'Match any' })}
              </button>
            ))}
          </div>
        )}
        <ul className="space-y-2">
          {value.conditions.map((c, i) => {
            const f = source?.fields.find((x) => x.key === c.field);
            const ops = f ? operatorsFor(catalog, f.type) : [];
            const op = catalog.operators.find((o) => o.op === c.op);
            const err = problemAt(problems, `conditions.${i}.field`) ?? problemAt(problems, `conditions.${i}.op`) ?? problemAt(problems, `conditions.${i}.value`);
            return (
              <li key={i} className="rounded-xl bg-surface-secondary/60 p-2">
                <div className="flex flex-wrap items-center gap-2">
                  <ListFilter className="h-4 w-4 shrink-0 text-content-tertiary" aria-hidden />
                  <select
                    aria-label={t('agent_rules.field', { defaultValue: 'Field' })}
                    className={clsx(fieldCls, 'min-w-0 basis-[calc(100%-2rem)] sm:basis-auto')}
                    value={c.field}
                    onChange={(e) => {
                      const nf = source?.fields.find((x) => x.key === e.target.value);
                      const first = nf ? operatorsFor(catalog, nf.type)[0] : undefined;
                      setCondition(i, { field: e.target.value, op: first?.op ?? c.op, value: undefined });
                    }}
                  >
                    {source?.fields.map((x) => (
                      <option key={x.key} value={x.key}>
                        {x.label}
                      </option>
                    ))}
                  </select>
                  <select
                    aria-label={t('agent_rules.operator', { defaultValue: 'Comparison' })}
                    className={fieldCls}
                    value={c.op}
                    onChange={(e) => setCondition(i, { op: e.target.value })}
                  >
                    {ops.map((o) => (
                      <option key={o.op} value={o.op}>
                        {OP_LABEL[o.op] ?? o.op}
                      </option>
                    ))}
                  </select>
                  {op?.needs_value && (
                    <input
                      aria-label={t('agent_rules.value', { defaultValue: 'Value' })}
                      className={clsx(fieldCls, 'w-32 min-w-0 flex-1 sm:flex-none')}
                      inputMode={f?.type === 'number' ? 'decimal' : undefined}
                      placeholder={f?.type === 'date' ? 'today-7' : f?.type === 'number' ? '0' : ''}
                      value={Array.isArray(c.value) ? c.value.join(', ') : String(c.value ?? '')}
                      onChange={(e) => {
                        const raw = e.target.value;
                        const next = c.op === 'in' || c.op === 'not_in'
                          ? raw.split(',').map((s) => s.trim()).filter(Boolean)
                          : f?.type === 'number' && raw.trim() !== '' && !Number.isNaN(Number(raw))
                            ? Number(raw)
                            : raw;
                        setCondition(i, { value: next });
                      }}
                      aria-invalid={!!problemAt(problems, `conditions.${i}.value`)}
                    />
                  )}
                  <button
                    type="button"
                    onClick={() => set({ conditions: value.conditions.filter((_, j) => j !== i) })}
                    className="ml-auto rounded-md p-1.5 text-content-tertiary hover:bg-surface-primary hover:text-semantic-error focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40"
                    aria-label={t('agent_rules.remove_condition', { defaultValue: 'Remove condition' })}
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
                <FieldError msg={err} />
              </li>
            );
          })}
        </ul>
        <button
          type="button"
          disabled={!source || value.conditions.length >= 12}
          onClick={() => {
            const f = source?.fields[0];
            if (!f) return;
            set({ conditions: [...value.conditions, { field: f.key, op: operatorsFor(catalog, f.type)[0]?.op ?? 'eq' }] });
          }}
          className="mt-2 inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-medium text-oe-blue hover:bg-oe-blue/5 focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40 disabled:opacity-50"
        >
          <Plus className="h-3.5 w-3.5" aria-hidden />
          {t('agent_rules.add_condition', { defaultValue: 'Add condition' })}
        </button>
      </Step>

      {/* 4. Propose */}
      <Step
        n={4}
        title={t('agent_rules.step.propose', { defaultValue: 'Propose' })}
        reading={t('agent_rules.reading.propose', {
          defaultValue: 'Nothing changes until someone applies the proposal. Each record is proposed once.',
        })}
      >
        <ul className="space-y-3">
          {value.actions.map((a, i) => {
            const spec = catalog.actions.find((x) => x.tool === a.tool);
            return (
              <li key={i} className="rounded-xl border border-border-light p-3">
                <div className="mb-2 flex items-center gap-2">
                  <Sparkles className="h-4 w-4 text-oe-blue" aria-hidden />
                  <select
                    aria-label={t('agent_rules.action', { defaultValue: 'Action' })}
                    className={fieldCls}
                    value={a.tool}
                    onChange={(e) => setAction(i, { tool: e.target.value, args: {} })}
                  >
                    {catalog.actions
                      .filter((x) => !x.sources.length || x.sources.includes(value.source))
                      .map((x) => (
                        <option key={x.tool} value={x.tool}>
                          {x.label}
                        </option>
                      ))}
                  </select>
                  {value.actions.length > 1 && (
                    <button
                      type="button"
                      onClick={() => set({ actions: value.actions.filter((_, j) => j !== i) })}
                      className="ml-auto rounded-md p-1.5 text-content-tertiary hover:text-semantic-error focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40"
                      aria-label={t('agent_rules.remove_action', { defaultValue: 'Remove action' })}
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  )}
                </div>
                <FieldError msg={problemAt(problems, `actions.${i}.tool`)} />
                <div className="grid gap-2 sm:grid-cols-2">
                  {spec?.fields
                    .filter((k) => k !== 'position_id')
                    .map((key) => {
                      const val = String(a.args[key] ?? '');
                      const wide = key === 'description' || key === 'question' || key === 'title' || key === 'subject';
                      const err = problemAt(problems, `actions.${i}.args.${key}`);
                      return (
                        <div key={key} className={clsx(wide && 'sm:col-span-2')}>
                          <label htmlFor={`${ids}-a${i}-${key}`} className="mb-0.5 block text-2xs font-medium uppercase tracking-wide text-content-tertiary">
                            {key.replace(/_/g, ' ')}
                            {spec.required.includes(key) && <span className="text-semantic-error"> *</span>}
                          </label>
                          <input
                            id={`${ids}-a${i}-${key}`}
                            className={clsx(fieldCls, 'w-full')}
                            value={val}
                            onChange={(e) => setAction(i, { ...a, args: { ...a.args, [key]: e.target.value } })}
                            aria-invalid={!!err}
                          />
                          {val.includes('{{') && (
                            <p className="mt-0.5 truncate text-2xs text-content-tertiary" title={renderTemplate(val, sample ?? {})}>
                              → {renderTemplate(val, sample ?? {})}
                            </p>
                          )}
                          <FieldError msg={err} />
                        </div>
                      );
                    })}
                </div>
                {tokens.length > 0 && (
                  <div className="mt-2 flex flex-wrap items-center gap-1">
                    <span className="mr-1 text-2xs text-content-tertiary">{t('agent_rules.insert', { defaultValue: 'Insert:' })}</span>
                    {tokens.map((tok) => (
                      <button
                        key={tok}
                        type="button"
                        onClick={() => {
                          const target = spec?.fields.find((k) => k === 'description' || k === 'question') ?? spec?.fields[0];
                          if (!target) return;
                          setAction(i, { ...a, args: { ...a.args, [target]: `${String(a.args[target] ?? '')}{{${tok}}}` } });
                        }}
                        className="rounded-md bg-surface-secondary px-1.5 py-0.5 font-mono text-2xs text-content-secondary hover:bg-oe-blue/10 hover:text-oe-blue focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40"
                      >
                        {`{{${tok}}}`}
                      </button>
                    ))}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
        {value.actions.length < 4 && (
          <button
            type="button"
            onClick={() => set({ actions: [...value.actions, { tool: 'propose_create_task', args: { title: '' } }] })}
            className="mt-2 inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-medium text-oe-blue hover:bg-oe-blue/5 focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40"
          >
            <Plus className="h-3.5 w-3.5" aria-hidden />
            {t('agent_rules.add_action', { defaultValue: 'Add action' })}
          </button>
        )}
      </Step>
    </div>
  );
}
