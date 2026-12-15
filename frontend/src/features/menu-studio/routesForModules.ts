// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { CATALOG_ROWS } from './composeMenu';
import type { MenuTier } from './menuTiers';

const RANK: Record<MenuTier, number> = { essentials: 0, common: 1, advanced: 2 };

/** Menu rows of these modules up to `upTo` tier, in catalogue order. */
export function routesForModules(modules: ReadonlySet<string>, upTo: MenuTier): string[] {
  return CATALOG_ROWS.filter((r) => r.module !== null && modules.has(r.module) && RANK[r.tier] <= RANK[upTo]).map(
    (r) => r.route,
  );
}
