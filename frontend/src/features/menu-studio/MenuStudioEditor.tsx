// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The body of Menu Studio, shared by the last Quick setup step and the Menu
// Studio dialog: areas, fine-tune by tier, pack recommendations and template,
// role views, density and the editable live preview. It edits a draft only;
// the caller publishes.

import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import {
  AlertTriangle,
  Box,
  Building,
  Calculator,
  CalendarDays,
  Check,
  ChevronDown,
  FileText,
  Globe,
  HardHat,
  Truck,
  Wallet,
  type LucideIcon,
} from 'lucide-react';
import { NAV_ITEM_BY_ROUTE } from '@/app/layout/workspaces';
import { Button } from '@/shared/ui';
import { CATALOG_ROWS, COMFORTABLE_ROWS, CORE_ROUTES, MENU_ROLES, rarelyUsed, type Density } from './composeMenu';
import { MENU_AREAS, AREA_BY_GROUP } from './menuAreas';
import {
  addRoute,
  dropRoute,
  moveGroup,
  moveRoute,
  namesFor,
  removeRoute,
  renameRoute,
  type MenuDraft,
} from './menuDraft';
import { ChangeSummary, MenuPreview } from './MenuPreview';
import type { PackMenuData } from './menuStudioApi';
import { rowDescription } from './rowDescription';
import { routesForModules } from './routesForModules';

const AREA_ICONS: Record<string, LucideIcon> = { Calculator, Box, CalendarDays, Truck, Wallet, HardHat, FileText, Building };

/** Presets a role view starts from (the server knows the same five roles). */
export const ROLE_PRESET: Record<string, string> = {
  estimator: 'estimator',
  project_manager: 'construction_manager',
  site: 'site_supervisor',
  procurement: 'procurement_manager',
  finance: 'commercial_manager',
};

export const ROLE_LABEL: Record<string, { key: string; def: string }> = {
  estimator: { key: 'menu_studio.role_estimator', def: 'Estimator' },
  project_manager: { key: 'menu_studio.role_project_manager', def: 'Project manager' },
  site: { key: 'menu_studio.role_site', def: 'Site' },
  procurement: { key: 'menu_studio.role_procurement', def: 'Procurement' },
  finance: { key: 'menu_studio.role_finance', def: 'Finance' },
};

export interface PresetModules {
  key: string;
  enabled_modules: readonly string[];
}

export interface MenuStudioEditorProps {
  draft: MenuDraft;
  onChange: (next: MenuDraft) => void;
  /** Rows before the last change, for the preview highlight. */
  previous?: readonly string[];
  /** Modules the chosen company types use: their common rows are offered as suggestions. */
  modules: ReadonlySet<string>;
  pack?: PackMenuData | null;
  countryName?: string | null;
  presets: readonly PresetModules[];
  /** Company presets the menu was built for, to offer a matching pack template. */
  chosenPresets?: ReadonlySet<string>;
  /** False for "My menu": no company edits, only density and role view. */
  canEditCompany: boolean;
}

export function MenuStudioEditor({
  draft,
  onChange,
  previous,
  modules,
  pack,
  countryName,
  presets,
  chosenPresets,
  canEditCompany,
}: MenuStudioEditorProps) {
  const { t, i18n } = useTranslation();
  const locale = i18n.language || 'en';
  const [viewAs, setViewAs] = useState<string | null>(null);
  const [area, setArea] = useState<string>(MENU_AREAS[0]!.id);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const inMenu = useMemo(() => new Set(draft.routes), [draft.routes]);
  const roleRemoved = useMemo(() => new Set(viewAs ? (draft.roles[viewAs] ?? []) : []), [draft.roles, viewAs]);
  const shown = viewAs ? draft.routes.filter((r) => !roleRemoved.has(r)) : draft.routes;
  const recommended = useMemo(
    () => new Map((pack?.menu_recommendations ?? []).map((r) => [r.module, r] as const)),
    [pack],
  );
  const template = useMemo(
    () =>
      (pack?.menu_templates ?? []).find((tpl) => !chosenPresets || tpl.for_presets.some((p) => chosenPresets.has(p))) ??
      null,
    [pack, chosenPresets],
  );

  const name = (route: string): string => {
    const item = NAV_ITEM_BY_ROUTE.get(route);
    return item ? t(item.labelKey, { defaultValue: item.defaultLabel ?? item.labelKey }) : route;
  };

  const toggle = (route: string) => {
    if (viewAs) {
      const current = draft.roles[viewAs] ?? [];
      const next = current.includes(route) ? current.filter((r) => r !== route) : [...current, route];
      onChange({ ...draft, roles: { ...draft.roles, [viewAs]: next } });
      return;
    }
    onChange(inMenu.has(route) ? removeRoute(draft, route) : addRoute(draft, route));
  };

  const areaRows = CATALOG_ROWS.filter((r) => AREA_BY_GROUP.get(r.group) === area);
  const tiers: { tier: 'essentials' | 'common' | 'advanced'; key: string; def: string }[] = [
    { tier: 'essentials', key: 'menu_studio.tier_essentials', def: 'Essentials' },
    { tier: 'common', key: 'menu_studio.tier_common', def: 'Common' },
    { tier: 'advanced', key: 'menu_studio.tier_advanced', def: 'Advanced' },
  ];
  const tooMany = shown.length > COMFORTABLE_ROWS;

  const applyTemplate = () => {
    if (!template) return;
    const routes = routesForModules(new Set(template.modules), 'essentials');
    let next: MenuDraft = { ...draft, routes: [], groupOrder: [] };
    for (const r of [...CORE_ROUTES, ...routes]) next = addRoute(next, r);
    onChange(next);
  };

  const suggestRole = (role: string) => {
    const preset = presets.find((p) => p.key === ROLE_PRESET[role]);
    const keep = new Set(routesForModules(new Set(preset?.enabled_modules ?? []), 'common'));
    const remove = draft.routes.filter((r) => !CORE_ROUTES.includes(r) && !keep.has(r));
    onChange({ ...draft, roles: { ...draft.roles, [role]: remove } });
  };

  return (
    <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[260px_minmax(0,1fr)_240px]">
      {/* Live preview, left as in the sidebar. Summary below, never over the rows. */}
      <div className="hidden min-h-0 flex-col gap-2 lg:flex">
        <MenuPreview
          className="min-h-0 flex-1"
          routes={shown}
          previous={previous}
          groupOrder={draft.groupOrder}
          names={namesFor(draft, locale)}
          density={draft.density}
          editable={canEditCompany && !viewAs}
          onMoveRow={(r, d) => onChange(moveRoute(draft, r, d))}
          onDropRow={(r, before) => onChange(dropRoute(draft, r, before))}
          onMoveGroup={(g, d) => onChange(moveGroup(draft, g, d))}
          onRename={(r, v) => onChange(renameRoute(draft, r, locale, v))}
        />
        <ChangeSummary before={previous ?? draft.routes} after={draft.routes} />
      </div>

      <div className="min-h-0 space-y-3 overflow-y-auto pe-1">
        {tooMany && (
          <div className="flex items-start gap-2 rounded-xl border border-semantic-warning/30 bg-semantic-warning-bg px-3 py-2.5 text-sm text-semantic-warning">
            <AlertTriangle size={16} className="mt-0.5 shrink-0" aria-hidden />
            <div className="min-w-0 flex-1">
              {t('menu_studio.too_many', {
                defaultValue:
                  'Rows in your menu: {{n}}. People find things faster under 30. Narrow it with a role view or move rare ones to More modules.',
                n: shown.length,
              })}
            </div>
            {canEditCompany && !viewAs && (
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  let next = draft;
                  for (const r of rarelyUsed(draft.routes).slice(0, draft.routes.length - COMFORTABLE_ROWS)) {
                    next = removeRoute(next, r);
                  }
                  onChange(next);
                }}
              >
                {t('menu_studio.move_rare', { defaultValue: 'Move rarely used' })}
              </Button>
            )}
          </div>
        )}

        {canEditCompany && template && !viewAs && (
          <div className="flex items-center gap-3 rounded-xl border border-border-light bg-surface-primary p-3">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-oe-blue/10 text-oe-blue">
              <Globe size={16} aria-hidden />
            </span>
            <div className="min-w-0 flex-1">
              <div className="text-sm font-semibold text-content-primary">
                {t('menu_studio.use_template', {
                  defaultValue: 'Use the {{name}} template',
                  name: t(template.name_key, { defaultValue: template.name }),
                })}
              </div>
              <div className="text-xs text-content-tertiary">
                {t('menu_studio.template_from_pack', {
                  defaultValue: 'From the {{pack}}, matches your company type.',
                  pack: pack?.slug ?? '',
                })}
              </div>
            </div>
            <Button size="sm" variant="secondary" onClick={applyTemplate}>
              {t('menu_studio.apply_template', { defaultValue: 'Use template' })}
            </Button>
          </div>
        )}

        {canEditCompany && recommended.size > 0 && !viewAs && (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="flex items-center gap-1 rounded-full bg-oe-blue/10 px-2 py-0.5 text-2xs font-semibold text-oe-blue">
              <Globe size={11} aria-hidden />
              {t('menu_studio.recommended_for', {
                defaultValue: 'Recommended for {{country}}',
                country: countryName ?? '',
              })}
            </span>
            {[...recommended.values()].flatMap((rec) =>
              routesForModules(new Set([rec.module]), 'advanced').slice(0, 1).map((route) => (
                <button
                  key={route}
                  type="button"
                  role="checkbox"
                  aria-checked={inMenu.has(route)}
                  title={t(rec.reason_key, { defaultValue: rec.reason })}
                  onClick={() => toggle(route)}
                  className={clsx(
                    'flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs transition-colors',
                    inMenu.has(route)
                      ? 'border-oe-blue/40 bg-oe-blue/10 text-oe-blue'
                      : 'border-border-light text-content-secondary hover:border-content-tertiary',
                  )}
                >
                  {inMenu.has(route) && <Check size={11} aria-hidden />}
                  {name(route)}
                </button>
              )),
            )}
          </div>
        )}

        <div className="flex flex-wrap gap-1.5" role="tablist" aria-label={t('menu_studio.areas', { defaultValue: 'Areas' })}>
          {MENU_AREAS.map((a) => {
            const Icon = AREA_ICONS[a.icon] ?? Box;
            const count = shown.filter((r) => AREA_BY_GROUP.get(CATALOG_ROWS.find((c) => c.route === r)?.group ?? '') === a.id).length;
            return (
              <button
                key={a.id}
                type="button"
                role="tab"
                aria-selected={area === a.id}
                onClick={() => setArea(a.id)}
                className={clsx(
                  'flex h-8 items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium transition-colors',
                  area === a.id
                    ? 'border-oe-blue bg-oe-blue/10 text-oe-blue'
                    : 'border-border-light text-content-secondary hover:border-content-tertiary',
                )}
              >
                <span className="flex h-5 w-5 items-center justify-center rounded-full bg-oe-blue text-white">
                  <Icon size={11} aria-hidden />
                </span>
                {t(a.labelKey, { defaultValue: a.defaultLabel ?? a.labelKey })}
                <span className="tabular-nums text-content-tertiary">{count}</span>
              </button>
            );
          })}
        </div>

        <div className="rounded-xl border border-border-light bg-surface-primary">
          {tiers.map(({ tier, key, def }) => {
            const rows = areaRows.filter((r) => r.tier === tier);
            if (rows.length === 0) return null;
            const folded = tier === 'advanced' && !showAdvanced;
            return (
              <div key={tier} className="border-b border-border-light last:border-b-0">
                <button
                  type="button"
                  className="flex w-full items-center justify-between px-3 py-2 text-left"
                  aria-expanded={!folded}
                  onClick={tier === 'advanced' ? () => setShowAdvanced((v) => !v) : undefined}
                >
                  <span className="oe-overline">{t(key, { defaultValue: def })}</span>
                  <span className="flex items-center gap-1 text-2xs tabular-nums text-content-tertiary">
                    {t('menu_studio.n_of_m_on', {
                      defaultValue: '{{n}} of {{m}} on',
                      n: rows.filter((r) => shown.includes(r.route)).length,
                      m: rows.length,
                    })}
                    {tier === 'advanced' && (
                      <ChevronDown size={12} className={clsx('transition-transform', !folded && 'rotate-180')} aria-hidden />
                    )}
                  </span>
                </button>
                {!folded && (
                  <ul>
                    {rows.map((row) => {
                      const item = NAV_ITEM_BY_ROUTE.get(row.route);
                      const Icon = item?.icon;
                      const rec = row.module ? recommended.get(row.module) : undefined;
                      const core = CORE_ROUTES.includes(row.route);
                      const outOfCompany = !!viewAs && !inMenu.has(row.route);
                      const checked = viewAs ? inMenu.has(row.route) && !roleRemoved.has(row.route) : inMenu.has(row.route);
                      const suggested = !viewAs && !checked && row.tier === 'common' && row.module !== null && modules.has(row.module);
                      const disabled = core || outOfCompany || (!canEditCompany && !viewAs);
                      return (
                        <li key={row.route} className="flex items-center gap-3 border-t border-border-light px-3 py-2 first:border-t-0">
                          <input
                            type="checkbox"
                            className="h-4 w-4 shrink-0 accent-oe-blue"
                            checked={checked}
                            disabled={disabled}
                            onChange={() => toggle(row.route)}
                            aria-label={name(row.route)}
                          />
                          {Icon && <Icon size={16} className="shrink-0 text-content-tertiary" aria-hidden />}
                          <div className="min-w-0 flex-1">
                            <div className="truncate text-sm font-medium text-content-primary">{name(row.route)}</div>
                            <div className="truncate text-xs text-content-tertiary">
                              {rec?.standard || (item ? rowDescription(item, t) : '') || ''}
                            </div>
                          </div>
                          {rec && (
                            <span className="flex shrink-0 items-center gap-1 rounded-full bg-oe-blue/10 px-2 py-0.5 text-2xs font-medium text-oe-blue" title={t(rec.reason_key, { defaultValue: rec.reason })}>
                              <Globe size={10} aria-hidden />
                              {countryName}
                            </span>
                          )}
                          {suggested && canEditCompany && (
                            <Button size="sm" variant="ghost" data-testid="menu-studio-add" onClick={() => toggle(row.route)}>
                              {t('menu_studio.add', { defaultValue: 'Add' })}
                            </Button>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            );
          })}
        </div>
      </div>

      <div className="min-h-0 space-y-3 overflow-y-auto">
        <section className="rounded-xl border border-border-light bg-surface-primary p-3">
          <h3 className="oe-card-title mb-2">{t('menu_studio.view_as', { defaultValue: 'View as' })}</h3>
          <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label={t('menu_studio.view_as', { defaultValue: 'View as' })}>
            {[null, ...MENU_ROLES].map((role) => (
              <button
                key={role ?? 'company'}
                type="button"
                data-role={role ?? 'company'}
                role="radio"
                aria-checked={viewAs === role}
                onClick={() => setViewAs(role)}
                className={clsx(
                  'rounded-full border px-2.5 py-1 text-xs font-medium transition-colors',
                  viewAs === role
                    ? 'border-oe-blue bg-oe-blue text-white'
                    : 'border-border-light text-content-secondary hover:border-content-tertiary',
                )}
              >
                {role
                  ? t(ROLE_LABEL[role]!.key, { defaultValue: ROLE_LABEL[role]!.def })
                  : t('menu_studio.company', { defaultValue: 'Company' })}
              </button>
            ))}
          </div>
          <p className="mt-2 text-xs text-content-tertiary">
            {t('menu_studio.roles_narrow', {
              defaultValue: 'Role views only narrow the company menu. They never add modules.',
            })}
          </p>
          {viewAs && canEditCompany && (draft.roles[viewAs]?.length ?? 0) === 0 && (
            <Button size="sm" variant="secondary" className="mt-2" onClick={() => suggestRole(viewAs)}>
              {t('menu_studio.suggest_role', { defaultValue: 'Narrow to this role' })}
            </Button>
          )}
        </section>

        <section className="rounded-xl border border-border-light bg-surface-primary p-3">
          <h3 className="oe-card-title mb-2">{t('menu_studio.density', { defaultValue: 'Density' })}</h3>
          <div className="flex h-8 rounded-lg border border-border-light p-0.5" role="radiogroup">
            {(['compact', 'normal', 'descriptions'] as Density[]).map((d) => (
              <button
                key={d}
                type="button"
                data-density={d}
                role="radio"
                data-oe-segment
                aria-checked={draft.density === d}
                aria-pressed={draft.density === d}
                onClick={() => onChange({ ...draft, density: d })}
                className={clsx(
                  'flex-1 rounded-sm px-1 text-xs font-medium leading-tight transition-colors',
                  draft.density === d ? 'bg-surface-secondary text-content-primary' : 'text-content-tertiary hover:text-content-primary',
                )}
              >
                {d === 'compact'
                  ? t('menu_studio.density_compact', { defaultValue: 'Compact' })
                  : d === 'normal'
                    ? t('menu_studio.density_normal', { defaultValue: 'Normal' })
                    : t('menu_studio.density_descriptions', { defaultValue: 'With descriptions' })}
              </button>
            ))}
          </div>
        </section>

        {canEditCompany && (pack?.menu_templates.length ?? 0) > 0 && (
          <section className="rounded-xl border border-border-light bg-surface-primary p-3">
            <h3 className="oe-card-title mb-2">{t('menu_studio.templates', { defaultValue: 'Templates' })}</h3>
            <ul className="space-y-1.5">
              {pack!.menu_templates.map((tpl) => (
                <li key={tpl.id} className="flex items-center gap-2 rounded-lg border border-border-light p-2">
                  <Globe size={14} className="shrink-0 text-oe-blue" aria-hidden />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-xs font-medium text-content-primary">
                      {t(tpl.name_key, { defaultValue: tpl.name })}
                    </div>
                    <div className="text-2xs text-content-tertiary">
                      {t('menu_studio.template_modules', { defaultValue: 'Modules: {{n}}', n: tpl.modules.length })}
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </div>
  );
}
