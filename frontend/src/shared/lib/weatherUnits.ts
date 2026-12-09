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

const KMH_PER_MPH = 1.609344;

const LABELS: Record<WeatherMeasure, Record<UnitSystem, string>> = {
  temperature: { metric: '°C', imperial: '°F' },
  wind: { metric: 'km/h', imperial: 'mph' },
  precipitation: { metric: 'mm', imperial: 'in' },
  visibility: { metric: 'km', imperial: 'mi' },
};

/** Display decimals per measure and system. */
const DECIMALS: Record<WeatherMeasure, Record<UnitSystem, number>> = {
  temperature: { metric: 1, imperial: 0 },
  wind: { metric: 1, imperial: 0 },
  precipitation: { metric: 1, imperial: 2 },
  visibility: { metric: 1, imperial: 1 },
};

const LINEAR_BASE: Partial<Record<WeatherMeasure, string>> = { precipitation: 'mm', visibility: 'km' };

export const cToF = (c: number): number => (c * 9) / 5 + 32;
export const fToC = (f: number): number => ((f - 32) * 5) / 9;

export function weatherUnitLabel(measure: WeatherMeasure, system: UnitSystem): string {
  const base = LINEAR_BASE[measure];
  return base && system === 'imperial' ? displayUnitFor(base, system) : LABELS[measure][system];
}

/** A metric-stored reading as the number to show in `system`. */
export function weatherToDisplay(measure: WeatherMeasure, metric: number, system: UnitSystem): number {
  if (system !== 'imperial') return metric;
  if (measure === 'temperature') return cToF(metric);
  if (measure === 'wind') return metric / KMH_PER_MPH;
  return toDisplayQuantity(metric, LINEAR_BASE[measure] as string, system).value;
}

/** A number typed in `system` back to the metric value that gets stored. */
export function weatherFromDisplay(measure: WeatherMeasure, typed: number, system: UnitSystem): number {
  if (system !== 'imperial') return typed;
  if (measure === 'temperature') return fToC(typed);
  if (measure === 'wind') return typed * KMH_PER_MPH;
  return fromDisplayQuantity(typed, LINEAR_BASE[measure] as string, system);
}

/** The reading rounded for display, no unit; trailing zeros dropped. */
export function weatherNumber(measure: WeatherMeasure, metric: number, system: UnitSystem): string {
  const v = weatherToDisplay(measure, metric, system);
  return String(Number(v.toFixed(DECIMALS[measure][system])));
}

/** `68°F`, `20 km/h`, `0.04 in`; `-` when there is no finite reading. */
export function formatWeather(
  measure: WeatherMeasure,
  metric: number | string | null | undefined,
  system: UnitSystem,
): string {
  if (metric === null || metric === undefined || metric === '' || !Number.isFinite(Number(metric))) return '-';
  const unit = weatherUnitLabel(measure, system);
  const n = weatherNumber(measure, Number(metric), system);
  return measure === 'temperature' ? `${n}${unit}` : `${n} ${unit}`;
}

/** The value a user typed in `system`, as the metric string to store (one decimal). */
export function weatherToStored(measure: WeatherMeasure, typed: string, system: UnitSystem): string {
  const n = parseFloat(typed);
  if (!Number.isFinite(n)) return typed;
  if (system !== 'imperial') return typed;
  return String(Math.round(weatherFromDisplay(measure, n, system) * 10) / 10);
}
