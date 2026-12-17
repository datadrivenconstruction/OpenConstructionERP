// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// State or province select in the project creation forms. It shows only when
// the country has subdivisions listed in the national data, so a project in a
// country without them sees no extra field. Names come from the data, not from
// translation keys.

import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { projectsApi } from './api';

interface Props {
  region: string;
  countryCode: string | null;
  /** ISO 3166-2 code, or '' when none is chosen. */
  value: string;
  onChange: (value: string) => void;
}

export function ProjectSubdivisionField({ region, countryCode, value, onChange }: Props) {
  const { t } = useTranslation();
  const regionKey = region === '__custom__' ? '' : region;
  const { data } = useQuery({
    queryKey: ['project-subdivisions', countryCode, regionKey],
    queryFn: () => projectsApi.subdivisions({ country_code: countryCode, region: regionKey }),
    staleTime: 5 * 60_000,
  });
  const options = data?.subdivisions ?? [];
  const known = options.some((o) => o.code === value);

  // A pick made for another country is dropped when the country changes.
  useEffect(() => {
    if (value && data && !known) onChange('');
  }, [value, data, known, onChange]);

  if (options.length === 0) return null;

  return (
    <div className="flex flex-col gap-1.5">
      <label className="oe-label" htmlFor="project-subdivision-select">
        {t('project.settings.location.subdivision', { defaultValue: 'State / province' })}
      </label>
      <select
        id="project-subdivision-select"
        value={known ? value : ''}
        onChange={(e) => onChange(e.target.value)}
        className="oe-select oe-input-lg cursor-pointer"
      >
        <option value="">{t('project_wizard.subdivision_none', { defaultValue: 'Not specified' })}</option>
        {options.map((o) => (
          <option key={o.code} value={o.code}>
            {o.name}
          </option>
        ))}
      </select>
    </div>
  );
}
