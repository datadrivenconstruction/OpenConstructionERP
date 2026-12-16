// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import type { TFunction } from 'i18next';
import type { NavItem } from '@/app/layout/navCatalog';
import { ALL_MODULES } from '@/features/onboarding/modules';
import { TIER_BY_ROUTE } from './menuTiers';

const DESC_BY_MODULE = new Map(ALL_MODULES.map((m) => [m.key, m.descriptionKey]));

/** The one-line description a row shows at density "With descriptions": its own
 *  help line, else its module's catalogue description, else nothing. */
export function rowDescription(item: NavItem, t: TFunction): string | undefined {
  if (item.helpKey) return t(item.helpKey, { defaultValue: item.defaultHelp ?? '' }) || undefined;
  const module = TIER_BY_ROUTE.get(item.to)?.module;
  const key = module ? DESC_BY_MODULE.get(module) : undefined;
  return key ? t(key) || undefined : undefined;
}
