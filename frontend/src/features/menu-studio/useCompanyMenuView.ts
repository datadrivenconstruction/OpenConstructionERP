// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The company menu as the sidebar draws it: a workspace (rows in sections, the
// rest under More modules) plus the density. Pinned and hidden rows are left
// to the sidebar's own gates, which already apply them (layer 1); this hook
// adds the role view, the company menu and the pack names (layers 2 and 3).

import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { navGroups } from '@/app/layout/navCatalog';
import type { Workspace, WorkspaceSection } from '@/app/layout/workspaces';
import { composeMenu, type ComposedMenu, type Density } from './composeMenu';
import { useCompanyMenu, usePackMenuData } from './menuStudioApi';

export const COMPANY_MENU_PRESET_KEY = 'company_menu';

const GROUP_BY_ID = new Map(navGroups.map((g) => [g.id, g]));

/** A composed menu as a sidebar workspace. */
export function workspaceFromComposed(menu: ComposedMenu): Workspace {
  const sections: WorkspaceSection[] = menu.sections.map((s) => ({
    id: s.id,
    labelKey: GROUP_BY_ID.get(s.id)?.labelKey ?? 'menu_studio.company_menu',
    defaultLabel: GROUP_BY_ID.get(s.id)?.defaultLabel ?? s.id,
    ...(s.label ? { label: s.label } : {}),
    rows: s.rows.map((r) => ({ to: r.route, ...(r.label ? { label: r.label } : {}) })),
  }));
  return {
    labelKey: 'menu_studio.company_menu',
    defaultLabel: 'Company menu',
    presetKey: COMPANY_MENU_PRESET_KEY,
    rows: sections.flatMap((s) => s.rows),
    sections,
  };
}

export interface CompanyMenuView {
  /** Null while there is no company menu: the sidebar shows what it showed before. */
  workspace: Workspace | null;
  density: Density;
  version: number | null;
  canPublish: boolean;
  loaded: boolean;
}

export function useCompanyMenuView(): CompanyMenuView {
  const { i18n } = useTranslation();
  const { data, isFetched } = useCompanyMenu();
  const { data: pack } = usePackMenuData();
  const locale = i18n.language || 'en';
  return useMemo(() => {
    const composed = composeMenu({
      doc: data?.payload ?? null,
      role: data?.personal?.role ?? null,
      locale,
      packLabels: pack?.menu_labels,
      density: data?.personal?.density ?? null,
    });
    return {
      workspace: composed && composed.rowCount > 0 ? workspaceFromComposed(composed) : null,
      density: composed?.density ?? data?.personal?.density ?? 'normal',
      version: data?.version ?? null,
      canPublish: data?.can_publish ?? false,
      loaded: isFetched,
    };
  }, [data, pack, locale, isFetched]);
}
