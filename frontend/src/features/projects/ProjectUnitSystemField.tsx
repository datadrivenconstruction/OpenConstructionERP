// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Unit system choice in the project creation wizard. The market decides the
// starting value (imperial for the US, Liberia and Myanmar, metric elsewhere)
// and the creator can switch it. Display-only, like ProjectUnitSystemCard.

import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import type { MeasurementSystem } from '@/stores/usePreferencesStore';
import { projectsApi } from './api';

interface Props {
  region: string;
  countryCode: string | null;
  /** The creator's own pick; empty while the market default applies. */
  value: MeasurementSystem | '';
  onChange: (value: MeasurementSystem) => void;
}

export function ProjectUnitSystemField({ region, countryCode, value, onChange }: Props) {
  const { t } = useTranslation();
  const regionKey = region === '__custom__' ? '' : region;
  const { data } = useQuery({
    queryKey: ['unit-system-default', countryCode, regionKey],
    queryFn: () => projectsApi.unitSystemDefault({ country_code: countryCode, region: regionKey }),
    staleTime: 5 * 60_000,
  });
  const shown: MeasurementSystem = value || data?.unit_system || 'metric';

  return (
    <div className="flex flex-col gap-1.5">
      <label className="oe-label" htmlFor="project-unit-system">
        {t('project_wizard.unit_system', { defaultValue: 'Units' })}
      </label>
      <select
        id="project-unit-system"
        value={shown}
        onChange={(e) => onChange(e.target.value as MeasurementSystem)}
        className="oe-select oe-input-lg cursor-pointer"
      >
        <option value="metric">{t('settings.metric', { defaultValue: 'Metric (m, kg)' })}</option>
        <option value="imperial">{t('settings.imperial', { defaultValue: 'Imperial (ft, lb)' })}</option>
      </select>
      <p className="text-2xs text-content-tertiary">
        {t('project_wizard.unit_system_hint', {
          defaultValue: 'Pre-selected from the region. Changeable later in Project Settings.',
        })}
      </p>
    </div>
  );
}
