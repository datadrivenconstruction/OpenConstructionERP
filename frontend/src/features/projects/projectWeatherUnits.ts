// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import type { UnitSystem } from '@/shared/lib/weatherUnits';
import type { Project } from './api';

/** The system a project reads weather in when it set one apart from its units, else null. */
export function projectWeatherUnits(project: Pick<Project, 'metadata'> | undefined): UnitSystem | null {
  const v = project?.metadata?.weather_units;
  return v === 'metric' || v === 'imperial' ? v : null;
}
