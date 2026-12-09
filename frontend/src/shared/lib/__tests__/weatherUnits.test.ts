import { describe, expect, it } from 'vitest';
import { cToF, fToC, formatWeather, weatherToStored, weatherUnitLabel } from '../weatherUnits';

describe('weatherUnits', () => {
  it('converts temperature with the offset', () => {
    expect(cToF(0)).toBe(32);
    expect(cToF(-40)).toBe(-40);
    expect(fToC(212)).toBe(100);
  });

  it('formats every measure in both systems', () => {
    expect(formatWeather('temperature', 20, 'metric')).toBe('20°C');
    expect(formatWeather('temperature', 20, 'imperial')).toBe('68°F');
    expect(formatWeather('wind', 16.09344, 'imperial')).toBe('10 mph');
    expect(formatWeather('wind', 12, 'metric')).toBe('12 km/h');
    expect(formatWeather('precipitation', 25.4, 'imperial')).toBe('1 in');
    expect(formatWeather('precipitation', 2.5, 'metric')).toBe('2.5 mm');
    expect(formatWeather('visibility', 10, 'imperial')).toBe('6.2 mi');
  });

  it('shows a dash for a missing reading', () => {
    expect(formatWeather('wind', null, 'imperial')).toBe('-');
    expect(formatWeather('temperature', '', 'metric')).toBe('-');
  });

  it('turns typed imperial values back into stored metric', () => {
    expect(weatherToStored('temperature', '68', 'imperial')).toBe('20');
    expect(weatherToStored('wind', '10', 'imperial')).toBe('16.1');
    expect(weatherToStored('precipitation', '1', 'imperial')).toBe('25.4');
    expect(weatherToStored('temperature', '20', 'metric')).toBe('20');
  });

  it('labels units per system', () => {
    expect(weatherUnitLabel('precipitation', 'imperial')).toBe('in');
    expect(weatherUnitLabel('visibility', 'imperial')).toBe('mi');
  });

  it('covers fuel, distance, speed and volume', () => {
    expect(formatWeather('fuel', 100, 'imperial')).toBe('26.4 gal');
    expect(formatWeather('fuel', 100, 'metric')).toBe('100 L');
    expect(formatWeather('distance', 100, 'imperial')).toBe('62.1 mi');
    expect(formatWeather('speed', 80, 'imperial')).toBe('50 mph');
    expect(formatWeather('volume', 100, 'imperial')).toBe('130.8 yd³');
    expect(formatWeather('volume', 100, 'metric')).toBe('100 m³');
    expect(weatherToStored('speed', '50', 'imperial')).toBe('80.5');
    expect(weatherToStored('fuel', '10', 'imperial')).toBe('37.9');
    expect(weatherToStored('volume', '130.8', 'imperial')).toBe('100');
  });
});
