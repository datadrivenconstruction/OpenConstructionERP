/**
 * Reader-language labels for the grouped pickers (region, classification
 * standard, currency) on the project forms.
 *
 * The option tables carry English text as a fallback only. Single-country
 * regions are named by the runtime (`regionOptionLabel`), currencies by
 * `Intl.DisplayNames`, group headings and the remaining region / standard
 * options by locale keys, so no label is printed in English to a reader of
 * another language.
 */
import type { TFunction } from 'i18next';
import { regionOptionLabel, type RegionOption } from './regionLabel';

export type OptionKind = 'region' | 'standard' | 'currency';

export interface LabelledGroup {
  group: string;
  options: RegionOption[];
}

const slug = (s: string): string => s.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');

export function groupLabel(t: TFunction, group: string): string {
  return t(`projects.group_${slug(group)}`, { defaultValue: group });
}

const currencyNames = new Map<string, Intl.DisplayNames | null>();

function currencyName(lang: string, code: string): string | null {
  let names = currencyNames.get(lang);
  if (names === undefined) {
    try {
      names = new Intl.DisplayNames([lang || 'en'], { type: 'currency', fallback: 'none' });
    } catch {
      names = null;
    }
    currencyNames.set(lang, names);
  }
  try {
    return names?.of(code) ?? null;
  } catch {
    return null;
  }
}

/** "EUR (€) - Euro" with the trailing name in the reader's language. */
export function currencyOptionLabel(option: RegionOption, lang: string): string {
  const m = /^([A-Z]{3}) \(([^)]*)\) - (.+)$/.exec(option.label);
  if (!m) return option.label;
  const name = currencyName(lang, m[1]!);
  return name ? `${m[1]} (${m[2]}) - ${name}` : option.label;
}

export function optionLabel(t: TFunction, kind: OptionKind, option: RegionOption, lang: string): string {
  if (option.value === '__custom__') {
    return t('projects.option_custom', { defaultValue: 'Custom...' });
  }
  if (kind === 'currency') return currencyOptionLabel(option, lang);
  if (kind === 'region' && option.iso) return regionOptionLabel(option, lang);
  return t(`projects.${kind}_opt.${slug(option.value)}`, { defaultValue: option.label });
}

export function labelInGroups(
  t: TFunction,
  kind: OptionKind,
  groups: LabelledGroup[],
  value: string,
  lang: string,
): string {
  if (!value) return '';
  for (const g of groups) {
    const o = g.options.find((x) => x.value === value);
    if (o) return optionLabel(t, kind, o, lang);
  }
  return value;
}
