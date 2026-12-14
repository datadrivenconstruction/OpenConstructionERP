// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The eight areas Menu Studio offers, each a set of sidebar sections
// (`navCatalog.ts` group ids). Switching an area off takes its rows out of the
// company menu; the screens stay under More modules and Ctrl+K.

export interface MenuArea {
  id: string;
  labelKey: string;
  defaultLabel: string;
  icon: string;
  groups: readonly string[];
}

export const MENU_AREAS: readonly MenuArea[] = [
  {
    id: 'estimating',
    labelKey: 'menu_studio.area_estimating',
    defaultLabel: 'Estimating',
    icon: 'Calculator',
    groups: ['grp_takeoff', 'grp_cost_data', 'grp_estimating', 'grp_estimate_detail', 'grp_rate_buildup', 'grp_estimating_ai'],
  },
  {
    id: 'design_bim',
    labelKey: 'menu_studio.area_design_bim',
    defaultLabel: 'Design and BIM',
    icon: 'Box',
    groups: ['grp_design', 'grp_drawings', 'grp_reality', 'grp_survey', 'grp_coordination'],
  },
  {
    id: 'planning',
    labelKey: 'menu_studio.area_planning',
    defaultLabel: 'Planning',
    icon: 'CalendarDays',
    groups: ['grp_scheduling', 'grp_cost_control'],
  },
  {
    id: 'procurement',
    labelKey: 'menu_studio.area_procurement',
    defaultLabel: 'Procurement',
    icon: 'Truck',
    groups: ['grp_procurement', 'grp_commercial', 'grp_change'],
  },
  {
    id: 'finance',
    labelKey: 'menu_studio.area_finance',
    defaultLabel: 'Finance',
    icon: 'Wallet',
    groups: ['grp_finance', 'grp_controls_bi'],
  },
  {
    id: 'site',
    labelKey: 'menu_studio.area_site',
    defaultLabel: 'Site',
    icon: 'HardHat',
    groups: ['grp_field', 'grp_site', 'grp_resources', 'grp_quality', 'grp_safety', 'grp_handover', 'grp_esg'],
  },
  {
    id: 'documents',
    labelKey: 'menu_studio.area_documents',
    defaultLabel: 'Documents',
    icon: 'FileText',
    groups: ['grp_records', 'grp_communication', 'grp_documents', 'grp_automation_ai'],
  },
  {
    id: 'development',
    labelKey: 'menu_studio.area_development',
    defaultLabel: 'Development',
    icon: 'Building',
    groups: ['grp_real_estate'],
  },
];

/** The area a sidebar section belongs to; `grp_overview` belongs to none and always stays. */
export const AREA_BY_GROUP: ReadonlyMap<string, string> = new Map(
  MENU_AREAS.flatMap((a) => a.groups.map((g) => [g, a.id] as const)),
);
