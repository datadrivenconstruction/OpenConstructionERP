// @ts-nocheck
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, renderHook, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { usePreferencesStore } from '@/stores/usePreferencesStore';

vi.mock('@/features/projects/api', () => ({ projectsApi: { update: vi.fn(), get: vi.fn() } }));

import { projectsApi } from '@/features/projects/api';
import { useProjectUnits, useProjectWeather } from '@/shared/hooks/useWeatherUnits';
import { ProjectWeatherUnitsCard } from '../ProjectWeatherUnitsCard';

function wrapper({ children }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  vi.clearAllMocks();
  usePreferencesStore.setState({ measurementSystem: 'metric' });
  projectsApi.update.mockResolvedValue({});
});

describe('weather units of a project', () => {
  it('follows the project until a system is chosen, then saves only that', async () => {
    render(<ProjectWeatherUnitsCard project={{ id: 'p1', metadata: { unit_system: 'imperial' } }} />, { wrapper });
    expect(screen.getByRole('radio', { name: 'Same as the project' }).getAttribute('aria-checked')).toBe('true');
    fireEvent.click(screen.getByRole('radio', { name: /°C/ }));
    await waitFor(() =>
      expect(projectsApi.update).toHaveBeenCalledWith('p1', { metadata: { weather_units: 'metric' } }),
    );
  });

  it('shows Celsius on an imperial project without touching its lengths', async () => {
    projectsApi.get.mockResolvedValue({ id: 'p1', metadata: { unit_system: 'imperial', weather_units: 'metric' } });
    const { result } = renderHook(() => ({ weather: useProjectWeather('p1'), units: useProjectUnits('p1') }), { wrapper });
    await waitFor(() => expect(result.current.units.system).toBe('imperial'));
    expect(result.current.weather.system).toBe('metric');
  });

  it('keeps following the project units when nothing is chosen', async () => {
    projectsApi.get.mockResolvedValue({ id: 'p1', metadata: { unit_system: 'imperial', weather_units: 'project' } });
    const { result } = renderHook(() => useProjectWeather('p1'), { wrapper });
    await waitFor(() => expect(result.current.system).toBe('imperial'));
  });
});
