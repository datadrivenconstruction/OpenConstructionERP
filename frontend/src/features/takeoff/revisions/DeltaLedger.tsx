import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { AlertTriangle } from 'lucide-react';
import clsx from 'clsx';
import { EmptyState, ErrorState, Skeleton } from '@/shared/ui';
import { revisionsApi, type PairBody } from './api';
import { signed } from './lib/model';

const tone = (v: string | number) => (Number(v) > 0 ? 'text-semantic-error' : Number(v) < 0 ? 'text-semantic-success' : 'text-content-tertiary');

function money(value: string, currency: string | null, locale: string): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return '-';
  try {
    return new Intl.NumberFormat(locale, { style: currency ? 'currency' : 'decimal', currency: currency ?? undefined, signDisplay: 'exceptZero', minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(n);
  } catch {
    return `${signed(n)} ${currency ?? ''}`.trim();
  }
}

/** Quantity change per condition and money per BOQ position between the two revisions. */
export function DeltaLedger({ body }: { body: PairBody }) {
  const { t, i18n } = useTranslation();
  const q = useQuery({
    queryKey: ['takeoff-revisions', 'ledger', body.projectId, body.fromId, body.toId],
    queryFn: () => revisionsApi.ledger(body),
    staleTime: 60_000,
  });
  if (q.isLoading)
    return (
      <div className="space-y-3 p-4" role="status" aria-busy="true">
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-40 w-full" />
      </div>
    );
  if (q.isError || !q.data) return <ErrorState title={t('takeoff_revisions.ledger_error', { defaultValue: 'The ledger could not be built' })} onRetry={() => void q.refetch()} />;
  const led = q.data;
  if (!led.conditions.length)
    return (
      <EmptyState
        title={t('takeoff_revisions.ledger_empty_title', { defaultValue: 'Nothing to compare yet' })}
        description={t('takeoff_revisions.ledger_empty_desc', { defaultValue: 'Neither revision has confirmed measurements. Measure, or carry measurements over from the earlier revision.' })}
      />
    );
  const loc = i18n.language;
  return (
    <div className="flex flex-col gap-5 p-4">
      <div className="grid grid-cols-2 gap-3">
        <div className="rounded-lg border border-border-light bg-surface-elevated p-3">
          <p className="text-2xs font-medium uppercase tracking-wide text-content-tertiary">{t('takeoff_revisions.net_impact', { defaultValue: 'Net cost impact' })}</p>
          {led.totals.length ? (
            led.totals.map((tot) => (
              <p key={tot.currency ?? 'none'} className={clsx('mt-1 text-xl font-semibold tabular-nums', tone(tot.cost_impact))}>
                {money(tot.cost_impact, tot.currency, loc)}
              </p>
            ))
          ) : (
            <p className="mt-1 text-xl font-semibold text-content-tertiary">-</p>
          )}
        </div>
        <div className="rounded-lg border border-border-light bg-surface-elevated p-3">
          <p className="text-2xs font-medium uppercase tracking-wide text-content-tertiary">{t('takeoff_revisions.changed_rows', { defaultValue: 'Changed measurements' })}</p>
          <p className="mt-1 text-xl font-semibold tabular-nums text-content-primary">{led.changed_rows}</p>
        </div>
      </div>
      {(led.unpriced_positions > 0 || led.truncated) && (
        <p className="flex items-start gap-2 rounded-md bg-semantic-warning-bg px-3 py-2 text-xs text-content-secondary" role="note">
          <AlertTriangle size={14} className="mt-0.5 shrink-0 text-semantic-warning" aria-hidden="true" />
          <span>
            {led.truncated && t('takeoff_revisions.ledger_truncated', { defaultValue: 'The drawing set is larger than the compare limit; totals are partial. ' })}
            {led.unpriced_positions > 0 &&
              t('takeoff_revisions.unpriced', {
                defaultValue: '{{n}} changed positions have no usable rate or mix units and are left out of the total.',
                n: led.unpriced_positions,
              })}
          </span>
        </p>
      )}
      <section aria-labelledby="led-cond">
        <h3 id="led-cond" className="mb-2 text-xs font-semibold text-content-primary">{t('takeoff_revisions.by_condition', { defaultValue: 'By condition' })}</h3>
        <div className="overflow-x-auto rounded-lg border border-border-light">
          <table className="w-full text-xs">
            <thead className="bg-surface-secondary text-content-tertiary">
              <tr>
                <th scope="col" className="px-3 py-2 text-start font-medium">{t('takeoff_revisions.condition', { defaultValue: 'Condition' })}</th>
                <th scope="col" className="px-3 py-2 text-end font-medium">{t('takeoff_revisions.before', { defaultValue: 'Before' })}</th>
                <th scope="col" className="px-3 py-2 text-end font-medium">{t('takeoff_revisions.after', { defaultValue: 'After' })}</th>
                <th scope="col" className="px-3 py-2 text-end font-medium">{t('takeoff_revisions.delta', { defaultValue: 'Change' })}</th>
                <th scope="col" className="px-3 py-2 text-end font-medium">{t('takeoff_revisions.cost', { defaultValue: 'Cost' })}</th>
              </tr>
            </thead>
            <tbody>
              {led.conditions.map((c) => (
                <tr key={`${c.group_name}|${c.unit}`} className="border-t border-border-light">
                  <td className="min-w-[7rem] px-3 py-2">
                    <span className="font-medium text-content-primary">{c.group_name}</span>
                    <span className="ms-1.5 text-content-tertiary">{c.unit}</span>
                    <span className="mt-0.5 block text-2xs text-content-tertiary">
                      {t('takeoff_revisions.counts', { defaultValue: '+{{a}} added, {{r}} removed, {{m}} modified', a: c.added, r: c.removed, m: c.modified })}
                    </span>
                  </td>
                  <td className="px-3 py-2 text-end tabular-nums text-content-secondary">{signed(c.old_quantity).replace(/^\+/, '')}</td>
                  <td className="px-3 py-2 text-end tabular-nums text-content-secondary">{signed(c.new_quantity).replace(/^\+/, '')}</td>
                  <td className={clsx('whitespace-nowrap px-3 py-2 text-end font-medium tabular-nums', tone(c.delta_quantity))}>{signed(c.delta_quantity)}</td>
                  <td className={clsx('whitespace-nowrap px-3 py-2 text-end tabular-nums', c.cost_impact ? tone(c.cost_impact) : 'text-content-tertiary')}>
                    {c.cost_impact ? money(c.cost_impact, c.cost_currency, loc) : '-'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <section aria-labelledby="led-pos">
        <h3 id="led-pos" className="mb-2 text-xs font-semibold text-content-primary">{t('takeoff_revisions.by_position', { defaultValue: 'BOQ positions' })}</h3>
        {led.positions.length === 0 ? (
          <p className="text-xs text-content-tertiary">{t('takeoff_revisions.no_positions', { defaultValue: 'No measurement is linked to a BOQ position.' })}</p>
        ) : (
          <ul className="divide-y divide-border-light overflow-hidden rounded-lg border border-border-light">
            {led.positions.map((p) => (
              <li key={p.position_id} className="flex items-start gap-3 px-3 py-2.5">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-xs font-medium text-content-primary">
                    <span className="me-1.5 tabular-nums text-content-tertiary">{p.ordinal}</span>
                    {p.description}
                  </p>
                  <p className="mt-0.5 text-2xs text-content-tertiary">
                    {signed(p.old_quantity).replace(/^\+/, '')} to {signed(p.new_quantity).replace(/^\+/, '')} {p.unit ?? ''}
                    {p.mixed_units && ` · ${t('takeoff_revisions.mixed_units', { defaultValue: 'mixed units, not priced' })}`}
                    {p.carried_pending > 0 && ` · ${t('takeoff_revisions.pending_review', { defaultValue: '{{n}} to review', n: p.carried_pending })}`}
                  </p>
                </div>
                <div className="text-end">
                  <p className={clsx('text-xs font-medium tabular-nums', tone(p.delta_quantity))}>{signed(p.delta_quantity)} {p.unit ?? ''}</p>
                  <p className={clsx('text-2xs tabular-nums', p.cost_impact ? tone(p.cost_impact) : 'text-content-tertiary')}>
                    {p.cost_impact ? money(p.cost_impact, p.cost_currency, loc) : '-'}
                  </p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
