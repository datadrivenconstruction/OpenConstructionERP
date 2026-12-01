import { describe, expect, it } from 'vitest';
import {
  breakdownBars,
  drillHref,
  getWidget,
  isInternalLink,
  listAddableWidgets,
  registerWidget,
} from '../widgetRegistry';

const Noop = () => null;

describe('widget registry', () => {
  it('a module can contribute a widget and the picker offers it', () => {
    registerWidget({
      code: 'test_holders',
      labelKey: 'x.holders',
      defaultLabel: 'Holders',
      addable: true,
      spanFull: true,
      component: Noop,
    });
    expect(getWidget('test_holders')?.spanFull).toBe(true);
    expect(listAddableWidgets().map((d) => d.code)).toContain('test_holders');
  });

  it('the picker leaves out a type the backend does not register', () => {
    registerWidget({ code: 'test_local', labelKey: 'x', defaultLabel: 'x', addable: true, component: Noop });
    expect(listAddableWidgets(['test_holders']).map((d) => d.code)).toEqual(['test_holders']);
  });

  it('an unknown type has no definition, so the caller falls back', () => {
    expect(getWidget('nope')).toBeUndefined();
    expect(getWidget(null)).toBeUndefined();
  });
});

describe('breakdownBars', () => {
  const breakdown = {
    by_discipline: {
      structural: { ready: 1, total: 2, pct: 50 },
      mep: { ready: 3, total: 3, pct: 100 },
      unspecified: { ready: 0, total: 1, pct: 0 },
    },
    by_company: { 'Contractor A': 4, 'Contractor B': 1 },
  };

  it('reads the named group by the named value, biggest first', () => {
    expect(breakdownBars(breakdown, 'by_discipline', 'pct')).toEqual([
      { key: 'mep', value: 100 },
      { key: 'structural', value: 50 },
      { key: 'unspecified', value: 0 },
    ]);
  });

  it('takes the first mapping and plain numbers when nothing is named', () => {
    expect(breakdownBars({ weeks: 12, by_company: breakdown.by_company }, null, null, 1)).toEqual([
      { key: 'Contractor A', value: 4 },
    ]);
  });

  it('is empty for a missing group', () => {
    expect(breakdownBars(breakdown, 'by_zone')).toEqual([]);
    expect(breakdownBars(undefined)).toEqual([]);
  });
});

describe('drill links', () => {
  it('appends the clicked group as a query parameter', () => {
    expect(drillHref('/projects/p/construction-control?tab=asbuilt', 'discipline', 'mep')).toBe(
      '/projects/p/construction-control?tab=asbuilt&discipline=mep',
    );
    expect(drillHref('/deadlines', 'company', 'A & B')).toBe('/deadlines?company=A%20%26%20B');
    expect(drillHref('/deadlines', null, 'x')).toBe('/deadlines');
  });

  it('follows only in-app routes', () => {
    expect(isInternalLink('/projects/p/cde')).toBe(true);
    expect(isInternalLink('https://example.com')).toBe(false);
    expect(isInternalLink('//example.com')).toBe(false);
    expect(isInternalLink(undefined)).toBe(false);
  });
});
