import type { TFunction } from 'i18next';

export interface CaptureFinding {
  severity: string;
  code: string;
  message: string;
  field: string | null;
  params?: Record<string, unknown>;
}

const SOURCE_DEFAULTS: Record<string, string> = {
  supplier: "the supplier's contact",
  project: 'the project',
  company: 'your company',
};

/** Where an assumed currency came from, as words for the middle of a sentence. */
export function currencySourceLabel(t: TFunction, source: unknown): string {
  const key = String(source ?? '');
  return key in SOURCE_DEFAULTS
    ? t(`finance.inbox.currency_from_${key}`, { defaultValue: SOURCE_DEFAULTS[key] })
    : key;
}

/** The finding in the reader's language; the server's English text when a code has no translation. */
export function findingText(t: TFunction, f: CaptureFinding): string {
  const params: Record<string, unknown> = { ...(f.params ?? {}) };
  if (f.code === 'currency_assumed') params.source = currencySourceLabel(t, params.source);
  return t(`finance.inbox.finding_${f.code.replace(/[^a-z0-9_]/gi, '_')}`, { defaultValue: f.message, ...params });
}
