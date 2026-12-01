// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Legends shared by the plan and 3D views of progress by zone. */

import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';

import { ZONE_STATUSES, type ZoneStatus } from './api';
import { PLAN_HEX, ZONE_STATUS_HEX } from './zoneMath';

export function statusLabel(t: TFunction, status: ZoneStatus): string {
  switch (status) {
    case 'not_started':
      return t('locations.status_not_started', { defaultValue: 'Not started' });
    case 'in_progress':
      return t('bim.install_status_in_progress', { defaultValue: 'In progress' });
    case 'done':
      return t('locations.status_done', { defaultValue: 'Done' });
    case 'inspected':
      return t('locations.status_inspected', { defaultValue: 'Inspected' });
    case 'issues':
      return t('locations.status_issues', { defaultValue: 'Issues' });
  }
}

function Legend({ title, items }: { title: string; items: [string, string][] }) {
  return (
    <div className="flex min-w-[150px] flex-col gap-1 rounded-lg border border-border-light bg-surface-primary px-3 py-2 shadow-sm">
      <span className="text-2xs font-semibold uppercase tracking-wide text-content-tertiary">{title}</span>
      {items.map(([colour, label]) => (
        <span key={label} className="flex items-center gap-1.5 text-2xs text-content-secondary">
          <span className="inline-block h-2 w-2 rounded-full" style={{ background: colour }} />
          {label}
        </span>
      ))}
    </div>
  );
}

export function StatusLegend() {
  const { t } = useTranslation();
  return (
    <Legend
      title={t('locations.legend_status', { defaultValue: 'Progress status' })}
      items={ZONE_STATUSES.map((s) => [ZONE_STATUS_HEX[s], statusLabel(t, s)])}
    />
  );
}

export function PlanLegend() {
  const { t } = useTranslation();
  return (
    <Legend
      title={t('locations.legend_plan', { defaultValue: 'Planned vs actual' })}
      items={[
        [PLAN_HEX.on_plan, t('locations.legend_on_plan', { defaultValue: 'On or ahead of plan' })],
        [PLAN_HEX.behind, t('locations.legend_behind', { defaultValue: 'Behind plan' })],
        [PLAN_HEX.no_plan, t('locations.legend_no_plan', { defaultValue: 'No plan for the period' })],
      ]}
    />
  );
}
