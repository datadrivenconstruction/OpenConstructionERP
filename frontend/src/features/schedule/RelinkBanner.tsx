// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// 4D viewer banner after a model re-upload or an accepted design revision:
// how many links were carried to the new model and how many were lost, with
// the list of activities that now have no linked elements.

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link2Off, X } from 'lucide-react';

import { Button } from '@/shared/ui';
import { scheduleApi } from './api';
import type { LinkRelink } from './relinkApi';

interface RelinkBannerProps {
  scheduleId: string;
  relink: LinkRelink;
}

export function RelinkBanner({ scheduleId, relink }: RelinkBannerProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [dismissed, setDismissed] = useState(false);

  const gantt = useQuery({
    queryKey: ['gantt', scheduleId, 'relink-lost'],
    queryFn: () => scheduleApi.getGantt(scheduleId),
    enabled: open,
  });
  if (dismissed) return null;
  // Exact list from the backend; models relinked before it was recorded fall back to unlinked activities.
  const lostIds = relink.lost_activity_ids ? new Set(relink.lost_activity_ids) : null;
  const unlinked = (gantt.data?.activities ?? []).filter((a) =>
    lostIds ? lostIds.has(a.id) : !a.bim_element_ids?.length,
  );
  const hiddenCount = Math.max(0, (relink.lost_activity_count ?? 0) - (relink.lost_activity_ids?.length ?? 0));

  return (
    <div
      data-testid="relink-banner"
      className="mb-3 rounded-xl border border-semantic-warning/30 bg-semantic-warning-bg/40 p-3 text-sm text-content-primary"
    >
      <div className="flex flex-wrap items-center gap-2">
        <Link2Off size={14} className="shrink-0 text-semantic-warning" />
        <span className="flex-1">
          {t('schedule.relink.banner', {
            defaultValue: '{{rematched}} links carried to the new model, {{lost}} lost',
            rematched: relink.rematched,
            lost: relink.lost,
          })}
        </span>
        {relink.lost > 0 && (
          <Button variant="secondary" size="sm" onClick={() => setOpen((v) => !v)}>
            {open
              ? t('schedule.relink.hide_lost', { defaultValue: 'Hide activities' })
              : t('schedule.relink.show_lost', { defaultValue: 'Show lost activities' })}
          </Button>
        )}
        <button
          type="button"
          onClick={() => setDismissed(true)}
          aria-label={t('common.dismiss', { defaultValue: 'Dismiss' })}
          className="rounded p-1 text-content-tertiary hover:text-content-primary"
        >
          <X size={14} />
        </button>
      </div>
      {open && (
        <div className="mt-2 border-t border-border-light pt-2" data-testid="relink-lost-list">
          <p className="mb-1 text-xs text-content-secondary">
            {lostIds
              ? t('schedule.relink.lost_exact_title', { defaultValue: 'Activities that lost links' })
              : t('schedule.relink.lost_title', { defaultValue: 'Activities without linked elements' })}
          </p>
          {gantt.isLoading ? (
            <p className="text-xs text-content-tertiary">{t('common.loading', { defaultValue: 'Loading...' })}</p>
          ) : unlinked.length === 0 ? (
            <p className="text-xs text-content-tertiary">
              {t('schedule.relink.lost_none', { defaultValue: 'Every activity still has linked elements.' })}
            </p>
          ) : (
            <ul className="max-h-48 space-y-0.5 overflow-auto text-xs">
              {unlinked.map((a) => (
                <li key={a.id}>
                  <span className="tabular-nums text-content-tertiary">{a.wbs_code}</span> {a.name}
                </li>
              ))}
            </ul>
          )}
          {hiddenCount > 0 && (
            <p className="mt-1 text-xs text-content-tertiary">
              {t('schedule.carry.more', { defaultValue: '+{{n}} more', n: hiddenCount })}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
