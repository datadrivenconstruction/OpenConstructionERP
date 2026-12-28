/** Default instalment names print on the offer, so they are written in the document language. */
import i18n, { loadLocaleResource } from '@/app/i18n';
import type { ScheduleRow } from './schedule';

/** Regional wording for document languages that share an interface bundle with their base language. */
const REGIONAL_NAMES: Record<string, Record<ScheduleRow['kind'], string>> = {
  'fr-ca': { deposit: 'Acompte', progress: 'Versement progressif', final: 'Solde final' },
};

export async function instalmentNames(locale: string): Promise<Record<ScheduleRow['kind'], string>> {
  const regional = REGIONAL_NAMES[locale.toLowerCase()];
  if (regional) return regional;
  await loadLocaleResource(locale);
  const t = i18n.getFixedT(locale);
  return {
    deposit: t('offers.schedule.name_deposit', { defaultValue: 'Deposit' }),
    progress: t('offers.schedule.name_progress', { defaultValue: 'Progress' }),
    final: t('offers.schedule.name_final', { defaultValue: 'Final' }),
  };
}

/** Rows that still carry the old language's default name take the new one; typed names stay, and the server renames company template rows. */
export async function renameDefaultInstalments(rows: ScheduleRow[], from: string, to: string): Promise<ScheduleRow[]> {
  const [before, after] = await Promise.all([instalmentNames(from), instalmentNames(to)]);
  return rows.map((r) => (!r.names && r.name === before[r.kind] ? { ...r, name: after[r.kind] } : r));
}
