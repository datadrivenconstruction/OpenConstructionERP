// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
import type { TFunction } from 'i18next';

/** Name of a booking's project; the server withholds it for restricted and inactive ones. */
export function projectLabel(
  share: { project_name: string | null; masked?: boolean; inactive?: boolean },
  t: TFunction,
): string {
  if (share.project_name != null) return share.project_name;
  return share.masked
    ? t('capacity.project_restricted', { defaultValue: 'Restricted project' })
    : t('capacity.project_inactive', { defaultValue: 'Inactive project' });
}
