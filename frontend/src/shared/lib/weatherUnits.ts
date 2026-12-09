// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Weather readings are stored metric (°C, km/h, mm, km). Every surface that
 * shows or captures one goes through this file, so the metric/imperial
 * decision and the factors live in one place. Length-like measures reuse the
 * shared quantity converter; only temperature (offset) and speed are added here.
 */
import { displayUnitFor, fromDisplayQuantity, toDisplayQuantity } from '@/shared/lib/unitConversion';

export type UnitSystem = 'metric' | 'imperial';
export type WeatherMeasure = 'temperature' | 'wind' | 'precipitation' | 'visibility';
/** Weather plus the other project-unit measures: fuel (L), haul/delivery distance (km), speed (km/h), bulk volume (m3). */
export type ProjectMeasure = WeatherMeasure | 'fuel' | 'distance' | 'speed' | 'volume';

const KMH_PER_MPH = 1.609344;
const YD3_PER_M3 = 1.30795062;

const LABELS: Record<ProjectMeasure, Record<UnitSystem, string>> = {
  temperature: { metric: '°C', imperial: '°F' },
  wind: { metric: 'km/h', imperial: 'mph' },
  precipitation: { metric: 'mm', imperial: 'in' },
  visibility: { metric: 'km', imperial: 'mi' },
  fuel: { metric: 'L', imperial: 'gal' },
  distance: { metric: 'km', imperial: 'mi' },
  speed: { metric: 'km/h', imperial: 'mph' },
  volume: { metric: 'm³', imperial: 'yd³' },
};

/** Display decimals per measure and system. */
const DECIMALS: Record<ProjectMeasure, Record<UnitSystem, number>> = {
  temperature: { metric: 1, imperial: 0 },
  wind: { metric: 1, imperial: 0 },
  precipitation: { metric: 1, imperial: 2 },
  visibility: { metric: 1, imperial: 1 },
  fuel: { metric: 1, imperial: 1 },
  distance: { metric: 1, imperial: 1 },
  speed: { metric: 1, imperial: 0 },
  volume: { metric: 1, imperial: 1 },
};

const LINEAR_BASE: Partial<Record<ProjectMeasure, string>> = { precipitation: 'mm', visibility: 'km', fuel: 'l', distance: 'km' };

export const cToF = (c: number): number => (c * 9) / 5 + 32;
export const fToC = (f: number): number => ((f - 32) * 5) / 9;

export function weatherUnitLabel(measure: ProjectMeasure, system: UnitSystem): string {
  if (measure === 'volume') return LABELS.volume[system];
  const base = LINEAR_BASE[measure];
  return base && system === 'imperial' ? displayUnitFor(base, system) : LABELS[measure][system];
}

/** A metric-stored reading as the number to show in `system`. */
export function weatherToDisplay(measure: ProjectMeasure, metric: number, system: UnitSystem): number {
  if (system !== 'imperial') return metric;
  if (measure === 'temperature') return cToF(metric);
  if (measure === 'wind' || measure === 'speed') return metric / KMH_PER_MPH;
  if (measure === 'volume') return metric * YD3_PER_M3;
  return toDisplayQuantity(metric, LINEAR_BASE[measure] as string, system).value;
}

/** A number typed in `system` back to the metric value that gets stored. */
export function weatherFromDisplay(measure: ProjectMeasure, typed: number, system: UnitSystem): number {
  if (system !== 'imperial') return typed;
  if (measure === 'temperature') return fToC(typed);
  if (measure === 'wind' || measure === 'speed') return typed * KMH_PER_MPH;
  if (measure === 'volume') return typed / YD3_PER_M3;
  return fromDisplayQuantity(typed, LINEAR_BASE[measure] as string, system);
}

/** The reading rounded for display, no unit; trailing zeros dropped. */
export function weatherNumber(measure: ProjectMeasure, metric: number, system: UnitSystem): string {
  const v = weatherToDisplay(measure, metric, system);
  return String(Number(v.toFixed(DECIMALS[measure][system])));
}

/** `68°F`, `20 km/h`, `0.04 in`; `-` when there is no finite reading. */
export function formatWeather(
  measure: ProjectMeasure,
  metric: number | string | null | undefined,
  system: UnitSystem,
): string {
  if (metric === null || metric === undefined || metric === '' || !Number.isFinite(Number(metric))) return '-';
  const unit = weatherUnitLabel(measure, system);
  const n = weatherNumber(measure, Number(metric), system);
  return measure === 'temperature' ? `${n}${unit}` : `${n} ${unit}`;
}

/** The value a user typed in `system`, as the metric string to store (one decimal). */
export function weatherToStored(measure: ProjectMeasure, typed: string, system: UnitSystem): string {
  const n = parseFloat(typed);
  if (!Number.isFinite(n)) return typed;
  if (system !== 'imperial') return typed;
  return String(Math.round(weatherFromDisplay(measure, n, system) * 10) / 10);
}
