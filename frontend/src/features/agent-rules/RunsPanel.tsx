// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * One run, explained: what was scanned, which records matched and why (each condition with the
 * value it saw), and what was or would be proposed. A live run can be rolled back as a whole.
 */
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import clsx from 'clsx';
import { Check, ExternalLink, RotateCcw, ShieldAlert, X } from 'lucide-react';
import { Badge, Button } from '@/shared/ui';
import type { Run, RunProposal, SourceDef } from './api';
import { fmtDate } from '@/shared/lib/formatters';
import { DATE_TIME, OP_LABEL, formatValue, runHeadline } from './lib';

const OUTCOME: Record<RunProposal['outcome'], { variant: 'blue' | 'success' | 'neutral' | 'error'; label: [string, string] }> = {
  would_propose: { variant: 'blue', label: ['agent_rules.outcome.would', 'Would propose'] },
  proposed: { variant: 'success', label: ['agent_rules.outcome.proposed', 'Proposed'] },
  already_proposed: { variant: 'neutral', label: ['agent_rules.outcome.already', 'Already proposed'] },
  invalid: { variant: 'error', label: ['agent_rules.outcome.invalid', 'Not valid'] },
};

export function RunSummary({ run }: { run: Run }) {
  const { t } = useTranslation();
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-2">
      <Badge variant={run.mode === 'dry_run' ? 'purple' : 'blue'} size="sm">
        {run.mode === 'dry_run'
          ? t('agent_rules.dry_run_n', { defaultValue: 'Dry run · {{n}} days', n: run.window_days ?? '' })
          : t('agent_rules.live', { defaultValue: 'Live' })}
      </Badge>
      {run.status !== 'ok' && (
        <Badge variant={run.status === 'rolled_back' ? 'neutral' : 'error'} size="sm">
          {run.status.replace('_', ' ')}
        </Badge>
      )}
      <span className="text-sm text-content-primary">{runHeadline(run)}</span>
      <span className="text-2xs text-content-tertiary">
        v{run.version} · {run.trigger} · {fmtDate(run.created_at, DATE_TIME)}
      </span>
    </div>
  );
}

export function RunDetail({
  run,
  source,
  onRollback,
  rollingBack,
}: {
  run: Run;
  source?: SourceDef;
  onRollback?: () => void;
  rollingBack?: boolean;
}) {
  const { t } = useTranslation();
  const label = (k: string) => source?.fields.find((f) => f.key === k)?.label ?? k;
  const canRollBack = run.mode === 'live' && run.status === 'ok' && run.actions.some((a) => a.status === 'proposed' || a.status === 'applied');
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <RunSummary run={run} />
        {canRollBack && onRollback && (
          <Button variant="secondary" size="sm" icon={<RotateCcw className="h-3.5 w-3.5" />} loading={rollingBack} onClick={onRollback}>
            {t('agent_rules.rollback', { defaultValue: 'Roll back run' })}
          </Button>
        )}
      </div>
      {run.error && (
        <div role="alert" className="flex gap-2 rounded-xl border border-semantic-error/30 bg-semantic-error/5 p-3 text-sm">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-semantic-error" aria-hidden />
          <div>
            <p className="font-medium text-content-primary">{run.error.message}</p>
            {run.error.params?.permission != null && (
              <p className="text-xs text-content-secondary">
                {t('agent_rules.missing_permission', { defaultValue: 'Missing permission: {{p}}', p: String(run.error.params.permission) })}
              </p>
            )}
          </div>
        </div>
      )}
      {run.mode === 'dry_run' && (
        <p className="text-xs text-content-tertiary">
          {t('agent_rules.dry_run_note', {
            defaultValue:
              'Checked records created or changed in the last {{n}} days against today’s data. Every proposal was validated as a live run would, then discarded; nothing was saved.',
            n: run.window_days ?? 30,
          })}
        </p>
      )}
      {run.status === 'ok' && run.results.length === 0 && (
        <p className="rounded-xl bg-surface-secondary p-4 text-center text-sm text-content-secondary">
          {t('agent_rules.no_matches', { defaultValue: 'No record matched. {{n}} checked.', n: run.scanned })}
        </p>
      )}
      <ul className="space-y-2">
        {run.results.map((r) => (
          <li key={r.entity_id} className="rounded-xl border border-border-light p-3">
            <div className="flex items-start justify-between gap-2">
              <p className="min-w-0 truncate text-sm font-medium text-content-primary" title={r.label ?? ''}>
                {r.label ?? r.entity_id}
              </p>
              {r.link && (
                <Link to={r.link} className="shrink-0 text-content-tertiary hover:text-oe-blue" aria-label={t('agent_rules.open_record', { defaultValue: 'Open record' })}>
                  <ExternalLink className="h-3.5 w-3.5" />
                </Link>
              )}
            </div>
            <div className="mt-1.5 flex flex-wrap gap-1">
              {r.conditions.map((c, i) => (
                <span
                  key={i}
                  className={clsx(
                    'inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-2xs',
                    c.held ? 'bg-semantic-success/10 text-semantic-success' : 'bg-surface-secondary text-content-tertiary',
                  )}
                >
                  {c.held ? <Check className="h-3 w-3" aria-hidden /> : <X className="h-3 w-3" aria-hidden />}
                  {label(c.field)} = {formatValue(c.seen) || '—'}
                  <span className="sr-only">
                    {' '}
                    ({OP_LABEL[c.op] ?? c.op} {formatValue(c.expected)})
                  </span>
                </span>
              ))}
            </div>
            <ul className="mt-2 space-y-1">
              {r.proposals.map((p, i) => {
                const o = OUTCOME[p.outcome];
                return (
                  <li key={i} className="flex flex-wrap items-baseline gap-2 text-xs">
                    <Badge variant={o.variant} size="sm">
                      {t(o.label[0], { defaultValue: o.label[1] })}
                    </Badge>
                    <span className="min-w-0 text-content-primary">{String(p.args?.title ?? p.args?.subject ?? p.title ?? '')}</span>
                    {p.error && <span className="text-semantic-error">{p.error.message}</span>}
                  </li>
                );
              })}
            </ul>
          </li>
        ))}
      </ul>
    </div>
  );
}
