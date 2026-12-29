import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import type { TFunction } from 'i18next';

import type { MapModule, ModulePaths, PlatformMap } from '../api';
import { DataPathsOverview } from '../DataPathsOverview';
import { buildFlowModel, listRows } from '../flowModel';
import { PhaseMapView } from '../PhaseMapView';

const t = ((_key: string, o?: { defaultValue?: string }) => o?.defaultValue ?? '') as unknown as TFunction;

const unread = { count: null, value: null, latest_at: null, state: 'unknown' as const, stale_count: null, active: false, reason: null };

const paths: ModulePaths = {
  module: 'oe_boq',
  declared: true,
  installed: true,
  why: '',
  roles: [],
  project_id: 'p1',
  currency: 'EUR',
  entities: [{ id: 'e', model: 'Position', label: '', route: '/boq', measure: 'count', live: unread }],
  paths: [],
  parameters: [],
  stale: [],
  technical: [],
  neighbours: [],
  generated_at: '',
};

const mapModule = (over: Partial<MapModule>): MapModule => ({
  name: 'oe_boq',
  display_name: 'BOQ',
  category: 'core',
  phase: 'estimate',
  declared: true,
  installed: true,
  why: '',
  roles: [],
  count: 12,
  counts: {},
  ...over,
});

const showMap = (module: MapModule) => {
  const map: PlatformMap = { project_id: 'p1', currency: 'EUR', modules: [module], edges: [], health: [], phases: ['estimate'], generated_at: '' };
  render(<PhaseMapView map={map} focus={null} query="" onSelect={() => undefined} />);
  return screen.getByTestId('dp-map-oe_boq').textContent;
};

describe('a number that could not be read', () => {
  it('is said on the module of the platform map', () => {
    expect(showMap(mapModule({ count: null, state: 'unknown' }))).toContain('Number unavailable');
  });

  it('is not said where the number was read', () => {
    const text = showMap(mapModule({ state: 'ok' }));
    expect(text).toContain('12');
    expect(text).not.toContain('Number unavailable');
  });

  it('is not told as a module without records', () => {
    render(
      <MemoryRouter>
        <DataPathsOverview model={buildFlowModel(t, paths)} />
      </MemoryRouter>,
    );
    const story = screen.getByTestId('dp-story').textContent;
    expect(story).toContain('Number unavailable');
    expect(story).not.toContain('has no records');
  });

  it('is said in the list and the CSV', () => {
    expect(listRows(buildFlowModel(t, paths)).map((r) => r.text)[0]).toContain('Number unavailable');
  });
});
