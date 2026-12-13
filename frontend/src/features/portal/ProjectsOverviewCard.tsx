// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// One line per project for a client who has several running in parallel: the
// next milestone and the next payment. Hidden with fewer than two projects;
// a single project is already covered by the cards below it.

import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { LayoutList } from 'lucide-react';
import { Badge, Card } from '@/shared/ui';
import { DateDisplay } from '@/shared/ui/DateDisplay';
import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';
import { listMyOverview } from './api';

export function ProjectsOverviewCard({ showPayments }: { showPayments: boolean }) {
  const { t } = useTranslation();
  const q = useQuery({ queryKey: ['portal-home', 'overview'], queryFn: () => listMyOverview(), staleTime: 60_000 });
  const rows = q.data ?? [];
  if (rows.length < 2) return null;

  return (
    <Card padding="none" className="w-full">
      <div className="flex items-center gap-2 border-b border-border-light px-4 py-3">
        <LayoutList size={16} className="text-oe-blue" />
        <h2 className="oe-card-title">{t('homeportal.overview_title', { defaultValue: 'All your projects' })}</h2>
      </div>
      <ul className="divide-y divide-border-light">
        {rows.map((r) => (
          <li key={r.id} className="grid gap-2 px-4 py-3 sm:grid-cols-3" data-testid="overview-row">
            <p className="text-sm font-medium text-content-primary">{r.name}</p>
            <p className="text-sm text-content-secondary">
              {r.next_milestone ? (
                <>
                  {r.next_milestone.name} · <DateDisplay value={r.next_milestone.expected_date} />{' '}
                  {r.late_milestones > 0 && (
                    <Badge variant="error">
                      {t('homeportal.overview_late', { defaultValue: '{{count}} late', count: r.late_milestones })}
                    </Badge>
                  )}
                </>
              ) : (
                t('homeportal.overview_no_milestone', { defaultValue: 'No upcoming milestone' })
              )}
            </p>
            {showPayments && (
              <p className="text-sm text-content-secondary">
                {r.next_payment ? (
                  <>
                    {r.next_payment.label} ·{' '}
                    <MoneyDisplay amount={r.next_payment.amount} currency={r.next_payment.currency} />
                    {r.next_payment.due_date && (
                      <>
                        {' · '}
                        <DateDisplay value={r.next_payment.due_date} />
                      </>
                    )}{' '}
                    {r.overdue_payments > 0 && (
                      <Badge variant="error">
                        {t('homeportal.overview_overdue', {
                          defaultValue: '{{count}} overdue',
                          count: r.overdue_payments,
                        })}
                      </Badge>
                    )}
                  </>
                ) : (
                  t('homeportal.overview_no_payment', { defaultValue: 'Nothing to pay' })
                )}
              </p>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}
