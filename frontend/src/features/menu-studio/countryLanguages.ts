// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Countries Quick setup offers and the interface languages each one is likely
// to want, in order. A language the app does not ship falls back to the
// nearest shipped one (`nearestShipped`). Country and language names come from
// `Intl.DisplayNames` in the reader's language, so nothing here is translated.

import { SUPPORTED_LANGUAGES } from '@/app/i18n';

/** ISO 3166-1 alpha-2 (lower case) -> languages, most likely first. */
export const COUNTRY_LANGUAGES: Readonly<Record<string, readonly string[]>> = {
  ae: ['ar', 'en'], am: ['en', 'ru'], ar: ['es-CL', 'es', 'en'], at: ['de', 'en'], au: ['en-GB', 'en'],
  az: ['en', 'ru', 'tr'], bd: ['bn', 'en'], be: ['nl', 'fr', 'de', 'en'], bg: ['bg', 'en'], bh: ['ar', 'en'],
  br: ['pt-BR', 'en'], bw: ['en'], by: ['ru', 'en'], ca: ['en', 'fr'], ch: ['de', 'fr', 'it', 'en'],
  cl: ['es-CL', 'es', 'en'], cn: ['zh', 'en'], co: ['es-CO', 'es', 'en'], cr: ['es', 'en'], cy: ['el', 'en'],
  cz: ['cs', 'en'], de: ['de', 'en'], dk: ['da', 'en'], do: ['es', 'en'], ec: ['es', 'en'], ee: ['et', 'en', 'ru'],
  eg: ['ar', 'en'], es: ['es', 'en'], fi: ['fi', 'sv', 'en'], fr: ['fr', 'en'], gb: ['en-GB', 'en'],
  gh: ['en'], gr: ['el', 'en'], hk: ['zh-HK', 'en'], hr: ['hr', 'en'], hu: ['hu', 'en'], id: ['id', 'en'],
  ie: ['en-GB', 'en'], il: ['he', 'en', 'ar'], in: ['en', 'hi'], ir: ['fa', 'en'], it: ['it', 'en'],
  jp: ['ja', 'en'], ke: ['en'], kg: ['en', 'ru', 'ky'], kr: ['ko', 'en'], kw: ['ar', 'en'],
  kz: ['en', 'ru', 'kk', 'tr'], lk: ['en'], lu: ['fr', 'de', 'en'], md: ['ro', 'ru', 'en'],
  mn: ['en', 'ru'], mx: ['es-MX', 'es', 'en'], my: ['en', 'id'], na: ['en'], ng: ['en'], nl: ['nl', 'en'],
  no: ['no', 'en'], np: ['en', 'hi'], nz: ['en-GB', 'en'], om: ['ar', 'en'], pa: ['es', 'en'], pe: ['es', 'en'],
  ph: ['en', 'fil'], pk: ['ur', 'en'], pl: ['pl', 'en'], pt: ['pt', 'en'], qa: ['ar', 'en'], ro: ['ro', 'en'],
  ru: ['ru', 'en'], sa: ['ar', 'en'], se: ['sv', 'en'], sg: ['en', 'zh'], sk: ['cs', 'en'], th: ['th', 'en'],
  tj: ['en', 'ru'], tr: ['tr', 'en'], ua: ['uk', 'en'], us: ['en-US', 'en', 'es'], uy: ['es', 'en'],
  uz: ['en', 'ru', 'uz', 'tr'], vn: ['vi', 'en'], za: ['en'],
};

export const QUICK_COUNTRIES: readonly string[] = Object.keys(COUNTRY_LANGUAGES);

const SHIPPED: readonly string[] = SUPPORTED_LANGUAGES.map((l) => l.code);

/** The shipped locale closest to `lang`: itself, its base language, else English. */
export function nearestShipped(lang: string): string {
  if (SHIPPED.includes(lang)) return lang;
  const base = lang.split('-')[0]!;
  if (SHIPPED.includes(base)) return base;
  const regional = SHIPPED.find((c) => c.startsWith(`${base}-`));
  return regional ?? 'en';
}

/** The languages to offer for a country, shipped ones only, in order, de-duplicated. */
export function languagesFor(country: string | null): string[] {
  const wanted = (country && COUNTRY_LANGUAGES[country]) || ['en'];
  return [...new Set(wanted.map(nearestShipped))];
}

/** Every shipped language, for "All languages". */
export function allLanguages(): string[] {
  return [...SHIPPED];
}

/** The localized name of a country, or the code. */
export function countryName(code: string, locale: string): string {
  try {
    return new Intl.DisplayNames([locale, 'en'], { type: 'region' }).of(code.toUpperCase()) ?? code.toUpperCase();
  } catch {
    return code.toUpperCase();
  }
}

/** A language in its own words and in the reader's language. */
export function languageNames(code: string, locale: string): { native: string; local: string } {
  const named = (loc: string) => {
    try {
      return new Intl.DisplayNames([loc, 'en'], { type: 'language' }).of(code) ?? code;
    } catch {
      return code;
    }
  };
  const native = named(code);
  return { native: native.charAt(0).toLocaleUpperCase(code) + native.slice(1), local: named(locale) };
}
