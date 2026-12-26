/** Default instalment names print on the offer, so they are written in the document language. */
import i18n, { loadLocaleResource } from '@/app/i18n';
import type { ScheduleRow } from './schedule';

export async function instalmentNames(locale: string): Promise<Record<ScheduleRow['kind'], string>> {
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
