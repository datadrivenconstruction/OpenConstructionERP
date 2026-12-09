// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useMemo } from 'react';
import { usePreferencesStore } from '@/stores/usePreferencesStore';
import {
  formatWeather,
  weatherNumber,
  weatherToStored,
  weatherUnitLabel,
  type WeatherMeasure,
} from '@/shared/lib/weatherUnits';

/** Weather formatting bound to the active (project) unit system. */
export function useWeatherUnits() {
  const system = usePreferencesStore((s) => s.measurementSystem);
  return useMemo(
    () => ({
      system,
      isImperial: system === 'imperial',
      format: (m: WeatherMeasure, v: number | string | null | undefined) => formatWeather(m, v, system),
      number: (m: WeatherMeasure, v: number) => weatherNumber(m, v, system),
      label: (m: WeatherMeasure) => weatherUnitLabel(m, system),
      toStored: (m: WeatherMeasure, typed: string) => weatherToStored(m, typed, system),
    }),
    [system],
  );
}
