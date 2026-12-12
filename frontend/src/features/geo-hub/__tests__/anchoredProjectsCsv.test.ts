import { afterEach, describe, expect, it } from 'vitest';
import { anchoredProjectsToCsv, defaultPanelCollapsed } from '../anchoredProjectsCsv';
import type { AnchoredProject } from '../types';

const P = (o: Partial<AnchoredProject>): AnchoredProject => ({
  project_id: 'p1',
  project_name: 'Tower',
  anchor_id: 'a1',
  lat: '52.5200000',
  lon: '13.4050000',
  alt: '34.00',
  region_code: 'DE',
  address: 'Alexanderplatz 1, Berlin',
  ...o,
});

describe('anchoredProjectsToCsv', () => {
  it('writes a header and one row per project with real coordinates', () => {
    const lines = anchoredProjectsToCsv([P({}), P({ project_id: 'p2', project_name: 'Bridge' })]).split('\r\n');
    expect(lines[0]).toBe('project_id,project_name,lat,lon,alt,region_code,address,status');
    expect(lines).toHaveLength(3);
    expect(lines[1]).toBe('p1,Tower,52.5200000,13.4050000,34.00,DE,"Alexanderplatz 1, Berlin",');
  });
  it('quotes commas/quotes and defuses spreadsheet formulas', () => {
    const csv = anchoredProjectsToCsv([P({ project_name: '=HYPERLINK("x")', address: null, region_code: null })]);
    expect(csv.split('\r\n')[1]).toContain(`"'=HYPERLINK(""x"")"`);
  });
});

describe('defaultPanelCollapsed', () => {
  afterEach(() => localStorage.clear());
  it('starts collapsed on a phone-width viewport when nothing is stored', () => {
    expect(defaultPanelCollapsed('oe.k', 390)).toBe(true);
    expect(defaultPanelCollapsed('oe.k', 1280)).toBe(false);
  });
  it('honours the stored choice over the viewport', () => {
    localStorage.setItem('oe.k', '0');
    expect(defaultPanelCollapsed('oe.k', 390)).toBe(false);
    localStorage.setItem('oe.k', '1');
    expect(defaultPanelCollapsed('oe.k', 1280)).toBe(true);
  });
});
