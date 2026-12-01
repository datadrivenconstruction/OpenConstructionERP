// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Pick one project location (site > building > level > zone / room / grid area).
 *
 * Any record that has a ``location_id`` (NCR, punch item, RFI, inspection, as-built, progress entry,
 * photo) uses this instead of free text, so its location can be counted, coloured and linked.
 */

import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';

import { listLocations, type ProjectLocation } from './api';

export interface LocationPickerProps {
  projectId: string;
  value: string | null;
  onChange: (id: string | null, location: ProjectLocation | null) => void;
  id?: string;
  disabled?: boolean;
  /** Limit the choice, e.g. to zones only. */
  kinds?: ProjectLocation['kind'][];
}

export function useProjectLocations(projectId: string) {
  return useQuery({
    queryKey: ['locations', projectId],
    queryFn: () => listLocations(projectId),
    enabled: !!projectId,
    staleTime: 60_000,
  });
}

export function LocationPicker({ projectId, value, onChange, id, disabled, kinds }: LocationPickerProps) {
  const { t } = useTranslation();
  const { data = [], isLoading } = useProjectLocations(projectId);
  const options = useMemo(
    () =>
      [...data]
        .filter((l) => !kinds || kinds.includes(l.kind))
        .sort((a, b) => a.path.localeCompare(b.path)),
    [data, kinds],
  );

  return (
    <select
      id={id}
      className="oe-select w-full"
      value={value ?? ''}
      disabled={disabled || isLoading}
      onChange={(e) => {
        const next = options.find((l) => l.id === e.target.value) ?? null;
        onChange(next?.id ?? null, next);
      }}
    >
      <option value="">
        {options.length === 0 && !isLoading
          ? t('locations.picker_empty', { defaultValue: 'No locations defined yet' })
          : t('locations.picker_none', { defaultValue: 'No location' })}
      </option>
      {options.map((l) => (
        <option key={l.id} value={l.id}>
          {`${l.path} · ${l.name}`}
        </option>
      ))}
    </select>
  );
}
