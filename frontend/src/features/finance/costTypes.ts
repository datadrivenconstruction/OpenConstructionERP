// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import type { TFunction } from 'i18next';

/** The cost types cost control uses (`app/core/cost_types.py`). */
export const COST_TYPES = ['labor', 'material', 'equipment', 'subcontractor', 'other'] as const;

export function costTypeLabel(t: TFunction, type: string): string {
  const labels: Record<string, string> = {
    labor: t('costmodel.cat_labor', { defaultValue: 'Labor' }),
    material: t('costmodel.cat_material', { defaultValue: 'Material' }),
    equipment: t('costmodel.cat_equipment', { defaultValue: 'Equipment' }),
    subcontractor: t('costmodel.cat_subcontractor', { defaultValue: 'Subcontractor' }),
    other: t('costmodel.cat_other', { defaultValue: 'Other' }),
  };
  return labels[type] ?? type;
}
