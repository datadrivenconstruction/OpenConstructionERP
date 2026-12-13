import { describe, it, expect, beforeAll } from 'vitest';
import i18next from 'i18next';
import { currencyOptionLabel, groupLabel, labelInGroups, optionLabel } from './optionLabels';
import { presetDescription, presetName } from '../boq/presets/labels';

// A reader of another language must not see the English table text: the
// pickers resolve group names and non-country options through locale keys,
// currencies through the runtime's own names.
const de = {
  'projects.group_europe': 'Europa',
  'projects.group_national_standards': 'Nationale Normen',
  'projects.region_opt.dach': 'DACH (Deutschland, Österreich, Schweiz)',
  'projects.standard_opt.bc3': 'BC3 (Spanien)',
  'projects.option_custom': 'Benutzerdefiniert...',
  'boq.preset_def.procurement.name': 'Beschaffung',
  'boq.preset_def.procurement.description': 'Lieferant, Lieferzeit, Bestellnummer',
};

let t: typeof i18next.t;

beforeAll(async () => {
  const inst = i18next.createInstance();
  await inst.init({ lng: 'de', fallbackLng: false, resources: { de: { translation: de } } });
  t = inst.t.bind(inst);
});

describe('project option labels in the reader language', () => {
  it('names the group headings through keys', () => {
    expect(groupLabel(t, 'Europe')).toBe('Europa');
    expect(groupLabel(t, 'National Standards')).toBe('Nationale Normen');
  });

  it('falls back to the English text only when no locale answers', () => {
    expect(groupLabel(t, 'Oceania')).toBe('Oceania');
  });

  it('translates region and standard options that are not one country', () => {
    expect(optionLabel(t, 'region', { value: 'DACH', label: 'DACH (Germany, Austria, Switzerland)' }, 'de')).toBe(
      'DACH (Deutschland, Österreich, Schweiz)',
    );
    expect(optionLabel(t, 'standard', { value: 'bc3', label: 'BC3 (Spain)' }, 'de')).toBe('BC3 (Spanien)');
  });

  it('names a single-country region with the runtime country names', () => {
    expect(optionLabel(t, 'region', { value: 'Croatia', label: 'Croatia', iso: 'HR' }, 'de')).toBe('Kroatien');
  });

  it('translates the custom entry', () => {
    expect(optionLabel(t, 'region', { value: '__custom__', label: 'Custom...' }, 'de')).toBe('Benutzerdefiniert...');
  });

  it('names currencies with the runtime currency names and keeps code and symbol', () => {
    expect(currencyOptionLabel({ value: 'GBP', label: 'GBP (£) - British Pound' }, 'de')).toBe('GBP (£) - Britisches Pfund');
    expect(currencyOptionLabel({ value: 'EUR', label: 'EUR (€) - Euro' }, 'en')).toBe('EUR (€) - Euro');
  });

  it('keeps a label that is not in the CODE (symbol) - Name shape', () => {
    expect(currencyOptionLabel({ value: '__custom__', label: 'Custom...' }, 'de')).toBe('Custom...');
  });

  it('resolves the selected value for the summary line the same way', () => {
    const groups = [{ group: 'Europe', options: [{ value: 'DACH', label: 'DACH (Germany, Austria, Switzerland)' }] }];
    expect(labelInGroups(t, 'region', groups, 'DACH', 'de')).toBe('DACH (Deutschland, Österreich, Schweiz)');
    expect(labelInGroups(t, 'region', groups, 'unknown', 'de')).toBe('unknown');
    expect(labelInGroups(t, 'region', groups, '', 'de')).toBe('');
  });
});

describe('column preset texts', () => {
  const preset = { id: 'procurement', name: 'Procurement', description: 'Supplier, lead time, PO number' };
  it('reads the name and description from keys', () => {
    expect(presetName(t, preset)).toBe('Beschaffung');
    expect(presetDescription(t, preset)).toBe('Lieferant, Lieferzeit, Bestellnummer');
  });
  it('falls back to the English text for an unknown preset', () => {
    expect(presetName(t, { id: 'nope', name: 'Nope' })).toBe('Nope');
  });
});
