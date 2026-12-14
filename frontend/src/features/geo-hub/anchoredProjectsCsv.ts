import type { AnchoredProject } from './types';

function cell(value: string | null | undefined): string {
  if (value == null) return '';
  // A name or address starting with = + - @ would run as a formula in a spreadsheet.
  const s = /^[=+\-@\t\r]/.test(value) ? `'${value}` : value;
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

const HEADER = ['project_id', 'project_name', 'lat', 'lon', 'alt', 'region_code', 'address', 'status'];

export function anchoredProjectsToCsv(projects: AnchoredProject[]): string {
  const rows = projects.map((p) =>
    [p.project_id, p.project_name, p.lat, p.lon, p.alt, p.region_code, p.address, p.status]
      .map(cell)
      .join(','),
  );
  return [HEADER.join(','), ...rows].join('\r\n');
}

/** Stored choice wins; with none, phones start collapsed so the list is a pill, not a wall over the map. */
export function defaultPanelCollapsed(lsKey: string, viewportWidth: number): boolean {
  try {
    const v = window.localStorage.getItem(lsKey);
    if (v === '1') return true;
    if (v === '0') return false;
  } catch {
    /* storage unavailable: fall through to viewport default */
  }
  return viewportWidth < 768;
}
