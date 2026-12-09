/** Reader-language name and description of a column preset. The preset table
 *  keeps English as the fallback; the stored column names stay as written. */
import type { TFunction } from 'i18next';
import type { ColumnPreset } from './index';

export function presetName(t: TFunction, preset: Pick<ColumnPreset, 'id' | 'name'>): string {
  return t(`boq.preset_def.${preset.id}.name`, { defaultValue: preset.name });
}

export function presetDescription(
  t: TFunction,
  preset: Pick<ColumnPreset, 'id' | 'description'>,
): string {
  return t(`boq.preset_def.${preset.id}.description`, { defaultValue: preset.description });
}
