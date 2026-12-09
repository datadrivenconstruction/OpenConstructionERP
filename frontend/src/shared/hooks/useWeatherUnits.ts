// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { usePreferencesStore } from '@/stores/usePreferencesStore';
import { projectsApi } from '@/features/projects/api';
import { projectUnitSystem, useProjectUnitSystem } from '@/features/projects/ProjectUnitSystemCard';
import {
  formatWeather,
  weatherNumber,
  weatherToDisplay,
  weatherToStored,
  weatherUnitLabel,
  type ProjectMeasure,
  type UnitSystem,
} from '@/shared/lib/weatherUnits';

/** Unit formatting bound to a fixed system. */
export function unitsFor(system: UnitSystem) {
  return {
    system,
    isImperial: system === 'imperial',
    format: (m: ProjectMeasure, v: number | string | null | undefined) => formatWeather(m, v, system),
    number: (m: ProjectMeasure, v: number) => weatherNumber(m, v, system),
    label: (m: ProjectMeasure) => weatherUnitLabel(m, system),
    toDisplay: (m: ProjectMeasure, v: number) => weatherToDisplay(m, v, system),
    toStored: (m: ProjectMeasure, typed: string) => weatherToStored(m, typed, system),
  };
}

/**
 * Formatting in the unit system of `projectId` (its own setting, so a row for
 * another project is not shown in the open project's units); without a project
 * the active display preference applies.
 */
export function useProjectUnits(projectId?: string | null) {
  const preference = usePreferencesStore((s) => s.measurementSystem);
  const { data: project } = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => projectsApi.get(projectId as string),
    enabled: !!projectId,
    staleTime: 60_000,
  });
  const system: UnitSystem = projectUnitSystem(project) ?? preference;
  return useMemo(() => unitsFor(system), [system]);
}

/** Applies the unit system of `projectId` to the display preference while the page is open. */
export function useApplyProjectUnits(projectId?: string | null): void {
  const { data: project } = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => projectsApi.get(projectId as string),
    enabled: !!projectId,
    staleTime: 60_000,
  });
  useProjectUnitSystem(project);
}

/** Weather formatting bound to the active (project) unit system. */
export function useWeatherUnits() {
  const system = usePreferencesStore((s) => s.measurementSystem);
  return useMemo(() => unitsFor(system), [system]);
}
