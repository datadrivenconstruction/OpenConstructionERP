// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useSolutionPackages } from '@/features/solution_packages/api';
import { isRouteHiddenByPackages } from '@/features/solution_packages/logic';
import { useWorkspaceMarketScope } from '@/features/market/api';
import { isRouteHiddenByMarket } from '@/features/market/logic';
import { useState, useCallback, useEffect, useMemo, useRef, Fragment, Suspense, lazy } from 'react';
import { createPortal } from 'react-dom';
import { useQuery } from '@tanstack/react-query';
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom';
import { CustomBranding } from './CustomBranding';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import {
  FolderOpen,
  Table2,
  CalendarDays,
  Boxes,
  Settings,
  Info,
  ChevronDown,
  ChevronUp,
  ChevronRight,
  Sparkles,
  X,
  ClipboardList,
  Users,
  HelpCircle,
  History,
  Plus,
  Search,
  Pin,
  PinOff,
  Eye,
  EyeOff,
  Pencil,
  Check,
  Github,
  Loader2,
  LayoutGrid,
  Palette,
  RotateCcw,
  type LucideIcon,
  SlidersHorizontal,
  ArrowDownToLine,
  ArrowUpToLine,
  AppWindow,
  ExternalLink,
  Link2,
} from 'lucide-react';
import {
  LEARN_GROUP_ID,
  canonicalGroupId,
  navGroups,
  type NavGroup,
  type NavItem,
} from './navCatalog';
import { isRowInDemo, useDemoModules, useDemoServer } from '@/shared/lib/useDemoModules';
import { LEARN_ANCHOR_ATTR, anchorRect, flyLearn } from './learnFlight';
import { SidebarToolsCollapse } from './SidebarToolsCollapse';
import { PRESET_WORKSPACES, resolveWorkspace, shownTab, workspaceSectionByRoute } from './workspaces';
import { useCompanyWorkspace } from './useCompanyWorkspace';
import { useCompanyMenuView } from '@/features/menu-studio/useCompanyMenuView';
import { rowDescription } from '@/features/menu-studio/rowDescription';
import { useMenuStudioStore } from '@/features/menu-studio/useMenuStudioStore';
import { useAuthStore } from '@/stores/useAuthStore';
import { useModuleStore } from '@/stores/useModuleStore';
import { useToastStore } from '@/stores/useToastStore';
import { copyTextNow, copyToClipboard } from '@/shared/lib/browser';
import { apiGet } from '@/shared/lib/api';
import { UpdateBadge, UpdateNotification } from '@/shared/ui/UpdateChecker';
import { AcademyMark } from '@/shared/ui/Logo';
import { useViewModeStore } from '@/stores/useViewModeStore';
import { useNavPendingStore } from '@/shared/lib/navigationProgress';
import { useRecentStore } from '@/stores/useRecentStore';
import { useGlobalSearchStore } from '@/stores/useGlobalSearchStore';
import { getModuleNavItems, navItemModuleId } from '@/modules/_registry';
import { RUNTIME_MODULE_ICONS, runtimeModuleRoute, useRuntimeUiEntries } from '@/features/modules/runtimeModules';
import { APP_VERSION } from '@/shared/lib/version';
import { useSidebarBadges } from '@/shared/hooks/useSidebarBadges';
import { useHiddenModules } from '@/shared/hooks/useHiddenModules';
import { useFooterPrefs } from '@/shared/lib/footerPrefs';
import { floatingPref } from '@/shared/lib/floatingPrefs';
import { usePartnerPack } from '@/shared/hooks/usePartnerPack';
import { applyPackMenu, visibleHiddenRoutes } from './packMenu';
import { useIsRTL } from '@/shared/hooks/useIsRTL';
import { preloadRouteOnHover, cancelRoutePreload } from '@/shared/lib/routePreload';
import { useI18nReady } from '@/shared/lib/useI18nReady';
import {
  useSidebarCollapseStore,
  SIDEBAR_WIDTH_FULL,
  SIDEBAR_WIDTH_ICON,
} from '@/stores/useSidebarCollapseStore';
import { SIDEBAR_DEFAULT_WIDTH, useSidebarPrefsStore } from '@/stores/useSidebarPrefsStore';
import { SidebarResizeHandle } from './SidebarResizeHandle';
import { RequestCustomModuleDialog } from '@/features/modules/RequestCustomModuleDialog';
import {
  useActiveProjectProfile,
  buildModuleGate,
} from '@/features/projects/useProjectProfile';
import { getIntlLocale } from '@/shared/lib/formatters';
import { useAppearanceStore } from '@/stores/useAppearanceStore';
import { sectionTone, useMenuIcon } from './menuIcons';
import { applyOrder, modeItems } from './menuLayout';
import { useMenuLayoutStore } from './useMenuLayoutStore';
import { SidebarLayoutsPanel } from './SidebarLayoutsPanel';
import type { SidebarLayoutData } from './sidebarLayouts';
import { suggestMenuChanges } from './menuUsage';
import { NavItemBadge } from './NavItemBadge';
import { MenuModeBar, MenuSuggestionCard, RailFlyoutGroup } from './MenuModeBar';
import { MenuOrganizer } from './MenuOrganizer';
import { chordForRoute, chordKey, chordRoutes, gChordPref } from '@/shared/lib/gChords';
import { publicAsset } from '@/shared/lib/publicAsset';

// The picker carries the curated icon catalogue; both load on first use.
const MenuIconPicker = lazy(() => import('./MenuIconPicker'));

const WIDE_QUERY = '(min-width: 1024px)';

/** True at the `lg` breakpoint and up, where the sidebar is docked. */
function useWideScreen(): boolean {
  const [wide, setWide] = useState(
    () => typeof window === 'undefined' || !window.matchMedia || window.matchMedia(WIDE_QUERY).matches,
  );
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return undefined;
    const mq = window.matchMedia(WIDE_QUERY);
    const onChange = () => setWide(mq.matches);
    mq.addEventListener?.('change', onChange);
    return () => mq.removeEventListener?.('change', onChange);
  }, []);
  return wide;
}

/** A menu row the user asked to give another icon. */
interface IconTarget {
  route: string;
  label: string;
  icon: LucideIcon;
}



/** An admin-grid tile. Extends NavItem with an optional `onClick`: when set,
 *  the tile runs that action in place instead of navigating to `to`. Used for
 *  the "Edit menu" tile, whose `to` is a non-routable sentinel. */
type AdminGridItem = NavItem & { onClick?: () => void };



// Admin / setup surfaces — rendered as a 2-column button grid pinned
// at the bottom of the sidebar (below the scroll area, above the
// GitHub/version footer). The grid is denser than the main nav list
// and keeps these always-available shortcuts out of the project-work
// flow. Role-gated items (audit log, permissions matrix) only render
// for admin/manager JWTs — backend `RequirePermission` remains
// authoritative; the client gate just keeps the grid tidy.
// Admin / setup surfaces — one 2-column button grid, ordered
// most-important → least-important. Permissions, Approval Routes and
// Validation Rules used to be three separate tiles here; they now share
// one "Governance" surface (/governance, three /modules-style tabs), so
// a single Governance tile sits right after Modules in the flow.
// Integrations is intentionally absent: it lives under Settings →
// Integrations, so a tile would duplicate it.
// Modules (/modules) and Governance (/governance) intentionally no longer
// appear as their own sidebar tiles - they are reached from inside Settings
// (Settings -> Modules / Governance links), which declutters the left menu.
// Their routes stay live, so any deep link or the Settings entries still work.
// Audit Log used to sit here as a role-gated tile. It moved into Settings
// (Settings -> Audit log, admin only) so the admin grid stays short and
// the security surfaces live together under Settings. Its route
// (`/admin/audit-log`) stays live for deep links. The slot it vacated now
// holds the "Edit menu" action tile (see `editMenuGridItem` below), which
// opens the sidebar customiser in place.
const adminGridItems: NavItem[] = [
  { labelKey: 'sidebar.admin_grid.settings', to: '/settings', icon: Settings },
  { labelKey: 'sidebar.admin_grid.users', to: '/users', icon: Users },
  { labelKey: 'sidebar.admin_grid.about', to: '/about', icon: Info },
];

/** Every row the "Edit menu" editor can hide: the catalogue rows plus the
 *  module rows registered at runtime. The structural rows stay out (dashboard,
 *  projects list, the settings, users and about tiles), and so do the Learn
 *  rows; the edit-menu tile is an action and not in either list. */
const PACK_MENU_KEEP_ROUTES = new Set(['/', '/projects']);
function hideableSidebarRoutes(): string[] {
  const routes = new Set<string>();
  for (const group of navGroups) {
    if (group.id === LEARN_GROUP_ID) continue;
    for (const item of group.items) routes.add(item.to);
    for (const mi of getModuleNavItems(group.dynamicGroupKey ?? group.id)) routes.add(mi.to);
  }
  return [...routes].filter((route) => !PACK_MENU_KEEP_ROUTES.has(route));
}

/** Flat lookup of every NavItem in the sidebar, keyed by `to`. The
 *  Pinned section uses this to resolve a stored route string into a
 *  full NavItem (with icon, labelKey, badge etc.) without duplicating
 *  the source-of-truth list. */
const ALL_NAV_ITEMS: Record<string, NavItem> = (() => {
  const map: Record<string, NavItem> = {};
  for (const group of navGroups) for (const item of group.items) map[item.to] = item;
  for (const item of adminGridItems) map[item.to] = item;
  return map;
})();

/** What a pinned route can resolve to: every menu row plus the tab rows the
 *  workspaces add (`/finance?tab=budgets`). Kept apart from `ALL_NAV_ITEMS`,
 *  which also feeds the active-row pick, so a workspace tab row cannot steal
 *  the highlight from its page's row in a menu that does not show it. A tab
 *  row pinned from a workspace stays in the Pinned section in any mode. */
const PINNABLE_ITEMS: Record<string, NavItem> = (() => {
  const map: Record<string, NavItem> = { ...ALL_NAV_ITEMS };
  for (const workspace of Object.values(PRESET_WORKSPACES)) {
    for (const item of resolveWorkspace(workspace)) map[item.to] ??= item;
  }
  return map;
})();

/** localStorage key for where the "Customize menu" button sits: 'top' | 'bottom'. */
const CUSTOMIZE_PLACE_KEY = 'oe.sidebar.customizePlace';

/** localStorage key for the open / closed state of "More modules". */
const MORE_OPEN_KEY = 'oe_sidebar_more_open';

function readMoreOpen(): boolean {
  try {
    return localStorage.getItem(MORE_OPEN_KEY) === '1';
  } catch {
    return false;
  }
}

/** Maps a static nav route (`NavItem.to`) to the id of the group that
 *  contains it. Used to auto-expand the group holding the active route so
 *  the user always sees where they are, even though every group starts
 *  collapsed. Dynamic (module-registry) rows are not here; their group
 *  auto-expands only if the active route is one of the static rows. */
const GROUP_ID_BY_ROUTE: Record<string, string> = (() => {
  const map: Record<string, string> = {};
  for (const group of navGroups) for (const item of group.items) map[item.to] = group.id;
  return map;
})();

/** Group ids the catalogue has today; a stored hidden id it no longer has
 *  (a group folded into another) hides nothing. */
const KNOWN_GROUP_IDS: ReadonlySet<string> = new Set(navGroups.map((group) => group.id));

/** Minimal shape of a backend module entry returned by `GET /v1/modules/`.
 *  We only read the fields needed to reconcile sidebar visibility with the
 *  server-side enabled/disabled state set on the System Modules tab. */
interface BackendModuleState {
  name: string;
  enabled: boolean;
  is_core: boolean;
}

/** Maps a sidebar route (`NavItem.to`) to the backend module manifest name
 *  (`oe_*`) that powers it. The full `to` is looked up first and the path
 *  without its query string second, so two rows on one path can belong to
 *  different modules (`/bim/rules` is the quantity rules of BIM Hub,
 *  `/bim/rules?mode=requirements` the compliance requirements). When that backend module is
 *  *explicitly* disabled on the System Modules tab, the route below is hidden
 *  so the sidebar never links to a 404/blank surface (the two enable systems
 *  — frontend `useModuleStore` and the backend module loader — were
 *  previously unreconciled, leaving disabled-backend routes live and broken).
 *
 *  Only optional (non-core) modules that own a sidebar route need an entry;
 *  core modules (Dashboard, Projects, BOQ, Costs, Settings, Modules, Users)
 *  can never be disabled and are intentionally absent. Routes not listed here
 *  are never gated by backend state (fail-open).
 *
 *  A list means the route draws on several modules and stays while any of
 *  them is on: the compliance view is the Requirements tab (oe_requirements)
 *  and the Rule Library (oe_bim_requirements), and the page drops the tab of
 *  whichever is off. */
export const ROUTE_BACKEND_MODULE: Record<string, string | readonly string[]> = {
  // Takeoff
  '/quantities': 'oe_takeoff',
  '/takeoff': 'oe_takeoff',
  '/dwg-takeoff': 'oe_dwg_takeoff',
  '/bim': 'oe_bim_hub',
  '/data-explorer': 'oe_cad',
  // Model coordination
  '/coordination': 'oe_coordination_hub',
  '/bim/federations': 'oe_bim_hub',
  '/clash': 'oe_clash',
  '/openings': 'oe_openings',
  '/bim/rules': 'oe_bim_hub',
  '/bim/rules?mode=requirements': ['oe_requirements', 'oe_bim_requirements'],
  '/requirements/matrix': 'oe_requirements',
  '/requirement-spec': 'oe_requirement_spec',
  '/geo': 'oe_geo_hub',
  // AI & tools
  '/ai-agents': 'oe_ai_agents',
  '/ai-agents/catalogue': 'oe_ai_agents',
  '/document-assistant': 'oe_doc_assistant',
  '/ai-agents/document': 'oe_doc_assistant',
  '/ai-agents/rules': 'oe_agent_rules',
  '/project-skills': 'oe_project_skills',
  '/advisor': 'oe_ai',
  '/chat': 'oe_erp_chat',
  '/pipelines': 'oe_pipelines',
  // Commercial
  '/crm': 'oe_crm',
  '/contracts': 'oe_contracts',
  '/framework-agreements': 'oe_framework_agreements',
  '/central-purchasing': 'oe_central_purchasing',
  '/payment-clock': 'oe_payment_clock',
  '/tax-withholding': 'oe_tax_withholding',
  '/china-tax': 'oe_china_pack',
  '/einvoice-clearance': 'oe_einvoice_clearance',
  '/cost-match': 'oe_cost_match',
  '/full-evm': 'oe_full_evm',
  '/fx': 'oe_fx',
  '/subcontractors': 'oe_subcontractors',
  '/bid-management': 'oe_bid_management',
  '/tenders': 'oe_bid_management',
  '/win-loss': 'oe_win_loss',
  '/tendering/solicitations': 'oe_solicitations',
  '/norms-registry': 'oe_norms_registry',
  '/estimate-archive': 'oe_estimate_archive',
  '/tendering': 'oe_tendering',
  '/quotes': 'oe_quote_capture',
  '/variations': 'oe_variations',
  '/moc': 'oe_moc',
  '/supplier-catalogs': 'oe_supplier_catalogs',
  '/design-options': 'oe_design_options',
  '/formwork': 'oe_formwork',
  // Real estate development
  '/property-dev': 'oe_property_dev',
  '/accommodation': 'oe_accommodation',
  '/leasing': 'oe_leasing',
  '/measurement-book': 'oe_measurement_book',
  '/service-charges': 'oe_service_charges',
  // Design
  '/design/overview': 'oe_design',
  '/design/editor': 'oe_design',
  '/design/brief': 'oe_design',
  '/design/revisions': 'oe_design',
  '/design/acceptance': 'oe_design',
  '/design/estimate': 'oe_design',
  '/design/start': 'oe_design',
  // Planning
  '/schedule': 'oe_schedule',
  '/schedule-advanced': 'oe_schedule_advanced',
  '/portfolio': 'oe_portfolio',
  '/capital-plan': 'oe_capital_plan',
  '/takt': 'oe_schedule_advanced',
  '/tasks': 'oe_tasks',
  '/5d': 'oe_costmodel',
  '/cost-control': 'oe_costmodel',
  '/risks': 'oe_risk',
  // Field operations
  '/daily-diary': 'oe_daily_diary',
  '/field-reports': 'oe_fieldreports',
  '/field-time': 'oe_field_time',
  '/site-sensors': 'oe_site_sensors',
  '/equipment': 'oe_equipment',
  '/haul-tickets': 'oe_haul_tickets',
  '/resources': 'oe_resources',
  '/dispatch': 'oe_dispatch',
  '/payroll': 'oe_payroll',
  '/cost-benchmarks': 'oe_cost_benchmarks',
  '/certified-payroll': 'oe_certified_payroll',
  '/service': 'oe_service',
  '/portal': 'oe_portal',
  // Quality
  '/validation': 'oe_validation',
  '/inspections': 'oe_inspections',
  '/construction-control': 'oe_construction_control',
  '/ncr': 'oe_ncr',
  '/punchlist': 'oe_punchlist',
  '/site-notices': 'oe_site_notices',
  '/closeout': 'oe_closeout',
  '/qms': 'oe_qms',
  // Safety & HSE
  '/safety': 'oe_safety',
  '/hse-advanced': 'oe_hse_advanced',
  '/carbon': 'oe_carbon',
  // Communication
  '/contacts': 'oe_contacts',
  '/meetings': 'oe_meetings',
  '/rfi': 'oe_rfi',
  '/submittals': 'oe_submittals',
  '/transmittals': 'oe_transmittals',
  '/correspondence': 'oe_correspondence',
  '/inbound-email': 'oe_inbound_email',
  '/collaboration': 'oe_collaboration',
  // Documentation
  '/cde': 'oe_cde',
  '/markups': 'oe_markups',
  // Finance & procurement
  '/finance': 'oe_finance',
  '/procurement': 'oe_procurement',
  '/changeorders': 'oe_changeorders',
  // Analytics & reports
  '/reports': 'oe_reporting',
  '/project-controls': 'oe_project_controls',
  '/bi-dashboards': 'oe_bi_dashboards',
  '/reporting': 'oe_reporting',
  '/architecture': 'oe_architecture_map',
  // v10.6.0 modules
  '/prefab': 'oe_prefab',
  '/cvr': 'oe_cvr',
  '/portfolio/wip': 'oe_wip_report',
  '/site-logistics': 'oe_site_logistics',
  '/commissioning': 'oe_commissioning',
  '/esg': 'oe_esg',
  '/product-specs': 'oe_product_specs',
  '/forms': 'oe_forms',
  // Delivery-lifecycle registers (v11.11 backend, surfaced in this wave).
  '/site-prep': 'oe_site_prep',
  '/site-inventory': 'oe_site_inventory',
  '/postcalc': 'oe_postcalc',
  '/temporary-works': 'oe_temporary_works',
  '/interface-management': 'oe_interface_management',
  '/defects-liability': 'oe_defects_liability',
  '/portfolio/guarantees': 'oe_guarantees',
  '/condition': 'oe_condition',
  '/accounting-sync': 'oe_accounting_sync',
  // International delivery / authority modules (frontends added this wave).
  '/authority-submissions': 'oe_authority_submission',
  '/review-authority': 'oe_review_authority',
  '/signing': 'oe_signing',
  '/source-data': 'oe_source_data',
  '/project-route': 'oe_project_route',
  '/site-supervision': 'oe_site_supervision',
  // Rows of optional modules a pack may switch off for a trade that has no
  // use for them (the Turkey MEP contractor pack does). Without an entry
  // here the row stayed in the menu and opened a screen whose API was gone.
  '/funding': 'oe_funding',
  '/rebar-schedule': 'oe_rebar_schedule',
  '/value': 'oe_value',
  // Optional modules a pack focus leaves off (no row used to be tied to them, so the focus never hid them).
  '/ai-estimate': 'oe_ai_estimator',
  '/ai-estimator': 'oe_ai_estimator',
  '/estimate-copilot': 'oe_ai_estimator',
  '/allowances': 'oe_allowances',
  '/assets': 'oe_assets',
  '/bcf': 'oe_bcf',
  '/benchmarks': 'oe_cost_benchmarks',
  '/cases': 'oe_cases',
  '/change-intelligence': 'oe_change_intelligence',
  '/claims-evidence': 'oe_claims_evidence',
  '/compliance/builder': 'oe_compliance',
  '/connectors': 'oe_connectors',
  '/cost-explorer': 'oe_cost_explorer',
  '/cutting': 'oe_cutting',
  '/drawing-compare': 'oe_drawing_compare',
  '/estimate-basis': 'oe_estimate_basis',
  '/labor-rates': 'oe_labor_rates',
  '/match-elements': 'oe_match_elements',
  '/methodologies': 'oe_methodology',
  '/module-builder': 'oe_module_builder',
  '/norm-expansion': 'oe_norm_expansion',
  '/phone-log': 'oe_phonelog',
  '/plan-room': 'oe_plan_room',
  '/pointcloud': 'oe_pointcloud',
  '/portfolio/capacity': 'oe_portfolio',
  '/portfolio/leveling': 'oe_portfolio',
  '/portfolio/guarantees/register': 'oe_guarantees',
  '/price-index': 'oe_price_index',
  '/property-dev/dashboards': 'oe_property_dev',
  '/property-dev/settings/document-templates': 'oe_property_dev',
  '/property-dev/settings/house-types': 'oe_property_dev',
  '/reconciliation': 'oe_reconciliation',
  '/resource-summary': 'oe_resource_summary',
  '/rfq-bidding': 'oe_rfq_bidding',
  '/rom-estimate': 'oe_rom_estimate',
  '/waste-factors': 'oe_waste_factors',
  '/workflows': 'oe_enterprise_workflows',
  '/admin/legal-entities': 'oe_legal_entities',
};

// localStorage key for collapsed state
const COLLAPSED_KEY = 'oe_sidebar_collapsed_v2';
const PINNED_KEY = 'oce-pinned-routes';
/** Legacy key used before the rename — migrated once on first read so
 *  existing users keep their pins without noticing the key change. */
const PINNED_KEY_LEGACY = 'oe_sidebar_pinned';
const MAX_PINNED = 5;
// Hidden-modules persistence is owned by `useHiddenModules()` — it stores
// the per-user list server-side under `metadata_.sidebar_hidden_modules`
// with localStorage as instant cache + offline fallback. The legacy global
// key `oe.sidebar_hidden_modules` was per-browser, leaked across user
// switches in the same browser, and is no longer read or written here.

function readCollapsedState(): Record<string, boolean> {
  try {
    const raw = localStorage.getItem(COLLAPSED_KEY);
    if (raw) return JSON.parse(raw);
  } catch {
    /* ignore */
  }
  return {};
}

function writeCollapsedState(state: Record<string, boolean>) {
  try {
    localStorage.setItem(COLLAPSED_KEY, JSON.stringify(state));
  } catch {
    /* ignore */
  }
}

function readPinned(): string[] {
  try {
    let raw = localStorage.getItem(PINNED_KEY);
    // One-time migration from the legacy key.
    if (!raw) {
      const legacy = localStorage.getItem(PINNED_KEY_LEGACY);
      if (legacy) {
        raw = legacy;
        localStorage.setItem(PINNED_KEY, legacy);
        localStorage.removeItem(PINNED_KEY_LEGACY);
      }
    }
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) return parsed.filter((p) => typeof p === 'string').slice(0, MAX_PINNED);
    }
  } catch {
    /* ignore */
  }
  return [];
}

function writePinned(arr: string[]) {
  try {
    localStorage.setItem(PINNED_KEY, JSON.stringify(arr));
  } catch {
    /* ignore */
  }
}

// Stable data-testid map for the ProductTour spotlight. Tests + the
// onboarding walk-through query the sidebar by these attributes
// rather than by label, so they survive i18n changes. Only routes the
// tour actually targets need an entry here; everything else falls
// through to the default `data-tour` attribute (if any).
const PRODUCT_TOUR_NAV_TESTIDS: Record<string, string> = {
  '/boq': 'sidebar-nav-boq',
  '/bim': 'sidebar-nav-bim',
  '/property-dev': 'sidebar-nav-property-dev',
  '/accommodation': 'sidebar-nav-accommodation',
  '/leasing': 'sidebar-nav-leasing',
  '/measurement-book': 'sidebar-nav-measurement-book',
  '/service-charges': 'sidebar-nav-service-charges',
  '/geo': 'sidebar-nav-geo-hub',
};

// Two-key keyboard shortcuts for the most-trafficked routes. The
// sequence is `G` then a single letter — the same convention modern
// SaaS apps use, so muscle memory transfers. We surface the hint inline
// next to the item so users can discover the shortcut without docs.
// The keys come from `shared/lib/gChords.ts`, where a person can remap them.

/** Addresses the router answers with a redirect, by the menu row they belong
 *  to. `/` redirects to `/dashboard`, so without this the Dashboard row
 *  (`to: '/'`) never lit. Exact addresses only: `/dashboards` is a
 *  different screen. */
const ROUTE_ALIASES: ReadonlyMap<string, string> = new Map([['/dashboard', '/']]);

/** Compute the single best-matching nav route for the current location.
 *  React Router's NavLink uses prefix matching, which lights up BOTH
 *  `/bim` and `/bim/rules` when the user is on `/bim/rules`. We pick
 *  the most specific match instead — query-aware exact match wins,
 *  then plain pathname match, then the longest prefix among nav items.
 *  Returns the chosen item's `to` string, or null when nothing matches.
 */
function pickActiveRoute(
  location: { pathname: string; search: string },
  routes: string[],
): string | null {
  const pathname = ROUTE_ALIASES.get(location.pathname) ?? location.pathname;
  const currentParams = new URLSearchParams(location.search);

  // 1) Query-aware exact match — `/takeoff?tab=measurements` wins over
  //    `/takeoff` and over the broader `/takeoff?tab=...` siblings when
  //    every required param value is present in the current URL. A page
  //    with tabs counts as showing the tab it draws, so plain `/finance`
  //    matches `/finance?tab=budgets` (`shownTab`).
  const queryMatches = routes
    .filter((r) => r.includes('?'))
    .filter((r) => {
      const [routePath, qs] = r.split('?');
      if (pathname !== routePath) return false;
      const want = new URLSearchParams(qs);
      for (const [k, v] of want) {
        const have = k === 'tab' ? shownTab(pathname, currentParams) : currentParams.get(k);
        if (have !== v) return false;
      }
      return true;
    });
  if (queryMatches.length > 0) {
    return queryMatches.sort((a, b) => b.length - a.length)[0]!;
  }

  // 2) Plain pathname matches: exact wins; otherwise longest prefix.
  let best: string | null = null;
  let bestLen = -1;
  for (const route of routes) {
    if (route.includes('?')) continue;
    if (route === pathname) {
      if (route.length > bestLen) {
        best = route;
        bestLen = route.length;
      }
      continue;
    }
    if (route !== '/' && pathname.startsWith(route + '/')) {
      if (route.length > bestLen) {
        best = route;
        bestLen = route.length;
      }
    } else if (route === '/' && pathname === '/') {
      if (route.length > bestLen) {
        best = route;
        bestLen = route.length;
      }
    }
  }
  return best;
}

export function Sidebar({ onClose }: { onClose?: () => void }) {
  const { t } = useTranslation();
  // The sidebar mounts at app boot, outside any Suspense boundary, exactly
  // like the Header. Under StrictMode's double-mount, `useTranslation`'s own
  // store subscription can be churned away and miss the bundle-added event
  // when a lazy locale chunk lands, freezing the nav on the English fallback.
  // This external-store subscription survives the remount and forces a
  // re-render whenever a bundle is merged; the returned value is unused.
  useI18nReady();
  const navigate = useNavigate();
  const menuLayout = useMenuLayoutStore((s) => s.layout);
  const dispatchMenu = useMenuLayoutStore((s) => s.dispatch);
  const menuUsage = useMenuLayoutStore((s) => s.usage);
  const recordMenuVisit = useMenuLayoutStore((s) => s.recordVisit);
  const dismissMenuSuggestion = useMenuLayoutStore((s) => s.dismiss);
  const [organizerOpen, setOrganizerOpen] = useState(false);
  const location = useLocation();
  const { isModuleEnabled } = useModuleStore();
  // Subscribed separately so the module-count summary at the foot of the nav
  // recomputes whenever a module is switched on or off.
  const enabledModules = useModuleStore((s) => s.enabledModules);
  // Hidden whole-sections (nav groups) the user has switched off via the
  // "Edit menu". Persisted in useModuleStore alongside module state; here we
  // read the list and the bulk setter the Save action commits to.
  const storedHiddenGroups = useModuleStore((s) => s.hiddenGroups);
  const hiddenGroups = useMemo(
    () => storedHiddenGroups.filter((id) => KNOWN_GROUP_IDS.has(id)),
    [storedHiddenGroups],
  );
  // In a demo the menu shows the modules its cards cover, nothing else.
  const demoModules = useDemoModules();
  const demoServer = useDemoServer();
  const demoSet = useMemo(() => (demoModules ? new Set(demoModules) : null), [demoModules]);
  const setHiddenGroups = useModuleStore((s) => s.setHiddenGroups);
  // The Learn card at the top hides and comes back in one click, outside the
  // Edit-menu working copy, so it writes straight through to the store.
  const setGroupHidden = useModuleStore((s) => s.setGroupHidden);
  const addToast = useToastStore((s) => s.addToast);
  const isAdvanced = useViewModeStore((s) => s.isAdvanced);
  // A company profile with a workspace (`workspaces.ts`) redefines Simple mode
  // for its users: the workspace rows in their order, then every other screen
  // under "More modules". Advanced mode is unchanged, and so is Simple mode
  // for a profile without a workspace.
  // A published company menu (Menu Studio) wins over the profile's workspace:
  // its rows in its sections and order, every other screen under More modules.
  const companyMenu = useCompanyMenuView();
  const profileWorkspace = useCompanyWorkspace();
  const workspace = companyMenu.workspace ?? profileWorkspace;
  const menuDensity = companyMenu.workspace ? companyMenu.density : 'normal';
  const openMenuStudio = useMenuStudioStore((s) => s.openStudio);
  const sidebarEditRequest = useMenuStudioStore((s) => s.sidebarEditRequest);
  const workspaceActive = workspace !== null && !isAdvanced;
  const workspaceItems = useMemo(
    () => (workspaceActive && workspace ? resolveWorkspace(workspace) : []),
    [workspaceActive, workspace],
  );
  const workspaceRoutes = useMemo(
    () => new Set(workspaceItems.map((item) => item.to)),
    [workspaceItems],
  );
  // The headings a long workspace is read by, and the rows its kind of
  // company has no use for, which stay out from under "More modules".
  const workspaceSections = useMemo(
    () => (workspaceActive && workspace ? workspaceSectionByRoute(workspace) : null),
    [workspaceActive, workspace],
  );
  const notForProfile = useMemo(
    () => new Set(workspaceActive && workspace ? (workspace.notForProfile ?? []) : []),
    [workspaceActive, workspace],
  );
  // Under "More modules" the groups show what Advanced mode shows: the point
  // of the workspace is that the rest is one click away, not behind a switch.
  const showAdvancedRows = isAdvanced || workspaceActive;
  const [moreOpen, setMoreOpen] = useState<boolean>(() => readMoreOpen());
  useEffect(() => {
    try {
      localStorage.setItem(MORE_OPEN_KEY, moreOpen ? '1' : '0');
    } catch {
      /* ignore */
    }
  }, [moreOpen]);
  const badgeCounts = useSidebarBadges();
  const openSearch = useGlobalSearchStore((s) => s.openModal);
  const collapsedToIcons = useSidebarCollapseStore((s) => s.iconified);
  const toggleCollapsed = useSidebarCollapseStore((s) => s.toggle);
  // The Rail menu view is the icon-only sidebar; its edge tab still opens the
  // full menu for a moment without changing the chosen view.
  // Phones keep the full drawer: a rail of bare icons is no help there.
  const wideScreen = useWideScreen();
  const railView = useAppearanceStore((s) => s.menu.view) === 'rail' && wideScreen;
  const [railOpen, setRailOpen] = useState(false);
  useEffect(() => {
    if (!railView) setRailOpen(false);
  }, [railView]);
  const iconified = railView ? !railOpen : collapsedToIcons;
  const toggleIconified = railView ? () => setRailOpen((open) => !open) : toggleCollapsed;
  // Right-click on a row: small menu to change its icon, then the picker.
  const [rowMenu, setRowMenu] = useState<(IconTarget & { x: number; y: number }) | null>(null);
  const [iconTarget, setIconTarget] = useState<IconTarget | null>(null);
  const iconOverrides = useAppearanceStore((s) => s.iconOverrides);
  const setIconOverride = useAppearanceStore((s) => s.setIconOverride);
  const openRowMenu = useCallback((target: IconTarget, x: number, y: number) => {
    setRowMenu({ ...target, x, y });
  }, []);
  const isRTL = useIsRTL();
  const userRole = useAuthStore((s) => s.userRole);
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);

  // Backend module enabled-state. The System Modules tab disables/enables
  // server-side plugins; without this, a backend-disabled module's sidebar
  // route stayed live and broke on click. We share the `['system-modules']`
  // query key with the Modules page so a successful toggle there invalidates
  // this query and the sidebar updates immediately. Fail-open: if the fetch
  // errors or is still loading, no route is hidden.
  const { data: runtimeUiEntries } = useRuntimeUiEntries();
  const { data: backendModules } = useQuery({
    queryKey: ['system-modules'],
    queryFn: () => apiGet<BackendModuleState[]>('/v1/modules/'),
    enabled: isAuthenticated,
    staleTime: 30 * 1000,
    gcTime: 5 * 60 * 1000,
  });

  // Set of backend module names that are EXPLICITLY disabled (non-core).
  const disabledBackendModules = useMemo(() => {
    const set = new Set<string>();
    for (const m of backendModules ?? []) {
      if (!m.is_core && !m.enabled) set.add(m.name);
    }
    return set;
  }, [backendModules]);

  // Modules the tenant's solution packages switched off (fail-open while loading).
  const { data: packageListing } = useSolutionPackages(isAuthenticated);
  const packageState = packageListing?.state;
  const { data: marketScope } = useWorkspaceMarketScope(isAuthenticated);

  // True when the sidebar route's backing backend module is disabled, on the
  // server or by the tenant's solution packages.
  const isRouteBackendDisabled = useCallback(
    (to: string) => {
      const path = to.split('?')[0]!;
      const owner = ROUTE_BACKEND_MODULE[to] ?? ROUTE_BACKEND_MODULE[path];
      if (!owner) return false;
      if (isRouteHiddenByPackages(owner, packageState)) return true;
      // Rows owned by another market's modules never show (fail-open while loading).
      if (isRouteHiddenByMarket(owner, marketScope)) return true;
      if (typeof owner === 'string') return disabledBackendModules.has(owner);
      return owner.every((name) => disabledBackendModules.has(name));
    },
    [disabledBackendModules, packageState, marketScope],
  );

  // Role-gate the admin grid. Items without a `roleGate` always show;
  // gated items only render when the current JWT role matches. The
  // backend `RequirePermission` decorator still enforces real access —
  // this is just to keep the sidebar tidy for non-admin users. The
  // hidden-state filter is applied further down (once `editMode` and
  // `hiddenModules` are in scope) so these bottom tiles can be hidden and
  // restored through the same Edit menu gesture as the nav rows.
  const roleVisibleAdminGridItems = adminGridItems.filter(
    (item) => !item.roleGate || (userRole && (item.roleGate as string[]).includes(userRole)),
  );

  // Drive the global CSS variable so both the aside (`w-sidebar`) and
  // the main-content offset (`lg:pl-sidebar`) shrink/grow in lockstep.
  // The variable lives on :root so it survives across remounts; we
  // reset it to the full width when the component unmounts only if it
  // was the one that shrunk it, to avoid stranding a 64px gutter when
  // the user logs out.
  const prefWidth = useSidebarPrefsStore((s) => s.width);
  useEffect(() => {
    document.documentElement.style.setProperty(
      '--oe-sidebar-width',
      iconified ? SIDEBAR_WIDTH_ICON : prefWidth === SIDEBAR_DEFAULT_WIDTH ? SIDEBAR_WIDTH_FULL : `${prefWidth}px`,
    );
  }, [iconified, prefWidth]);

  // Map route paths → open-item counts for sidebar badges
  const badgeMap: Record<string, number> = {
    '/tasks': badgeCounts.tasks,
    '/rfi': badgeCounts.rfi,
    '/safety': badgeCounts.safety,
  };

  // Initialize collapsed state from localStorage, falling back to group defaults
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>(() => {
    const stored = readCollapsedState();
    const initial: Record<string, boolean> = {};
    for (const group of navGroups) {
      initial[group.id] = stored[group.id] ?? !group.defaultOpen;
    }
    return initial;
  });

  // Pinned routes — small starter section above the first group. Users
  // pin/unpin via the small icon-button that appears on item hover.
  const [pinned, setPinned] = useState<string[]>(() => readPinned());

  // ── Menu editor state ───────────────────────────────────────────────
  // `hiddenModules` is the *persisted* set — drives which rows are
  // filtered out of the rendered nav in normal mode. Persistence is
  // owned by `useHiddenModules()`: server-side per-user with localStorage
  // as instant cache + offline fallback (multi-device safe).
  // `editMode` is the transient "Edit menu" toggle.
  // `editingHidden` is the in-memory working copy users edit while in
  // edit mode; only committed to `hiddenModules` on Save.
  // Two independent working copies: one for individual rows (`editingHidden`,
  // routes) and one for whole sections (`editingHiddenGroups`, group ids).
  // Both are seeded on entry and committed together on Save, so hiding a
  // module and hiding a section share one Save/Cancel gesture.
  const { hiddenModules, setHiddenModules, isLoading: hiddenLoading } = useHiddenModules();
  const { data: activePack } = usePartnerPack();
  // Optional footer buttons the user switched off in Settings > General.
  const footerPrefs = useFooterPrefs();

  // A framework pack focuses the menu, once, through the same list the editor
  // writes: its own modules and the core rows stay, every other row the editor
  // can hide is hidden. Waits for the server copy so a
  // choice made on another device is not overwritten.
  useEffect(() => {
    if (hiddenLoading || !activePack) return;
    const next = applyPackMenu({
      hidden: hiddenModules,
      activeSlug: activePack.active ? (activePack.manifest?.slug ?? null) : null,
      packModules: activePack.manifest?.default_modules ?? [],
      routeModules: ROUTE_BACKEND_MODULE,
      hideableRoutes: hideableSidebarRoutes(),
    });
    if (next) setHiddenModules(next);
  }, [hiddenLoading, activePack, hiddenModules, setHiddenModules]);
  const hiddenRowCount = visibleHiddenRoutes(hiddenModules).length;
  const [editMode, setEditMode] = useState(false);
  // Where the "Customize menu" button sits: top of the menu by default, or the
  // bottom panel once the user has moved it there. Remembered per browser.
  const [customizeAtBottom, setCustomizeAtBottom] = useState(() => {
    try {
      return localStorage.getItem(CUSTOMIZE_PLACE_KEY) === 'bottom';
    } catch {
      return false;
    }
  });
  const moveCustomize = useCallback((toBottom: boolean) => {
    setCustomizeAtBottom(toBottom);
    try {
      localStorage.setItem(CUSTOMIZE_PLACE_KEY, toBottom ? 'bottom' : 'top');
    } catch {
      /* storage blocked: the choice lasts for this session only */
    }
  }, []);
  const [editingHidden, setEditingHidden] = useState<string[]>([]);
  const [editingHiddenGroups, setEditingHiddenGroups] = useState<string[]>([]);

  const enterEditMode = useCallback(() => {
    setEditingHidden(hiddenModules);
    setEditingHiddenGroups(hiddenGroups);
    setEditMode(true);
  }, [hiddenModules, hiddenGroups]);
  // "Edit rows in the sidebar" from Menu Studio's My menu opens this editor.
  const lastEditRequest = useRef(sidebarEditRequest);
  useEffect(() => {
    if (sidebarEditRequest === lastEditRequest.current) return;
    lastEditRequest.current = sidebarEditRequest;
    enterEditMode();
  }, [sidebarEditRequest, enterEditMode]);

  const cancelEditMode = useCallback(() => {
    setEditMode(false);
    setEditingHidden([]);
    setEditingHiddenGroups([]);
  }, []);

  // Sections can change outside the editor while it is open: the top bar's
  // graduation cap puts Learn back. Carry every such change into the working
  // copy, or Save would write the copy taken at entry and undo it.
  const prevHiddenGroups = useRef(hiddenGroups);
  useEffect(() => {
    const before = prevHiddenGroups.current;
    prevHiddenGroups.current = hiddenGroups;
    if (!editMode || before === hiddenGroups) return;
    const shown = before.filter((g) => !hiddenGroups.includes(g));
    const hidden = hiddenGroups.filter((g) => !before.includes(g));
    if (shown.length === 0 && hidden.length === 0) return;
    setEditingHiddenGroups((prev) => [
      ...prev.filter((g) => !shown.includes(g)),
      ...hidden.filter((g) => !prev.includes(g)),
    ]);
  }, [hiddenGroups, editMode]);

  const saveEditMode = useCallback(() => {
    setHiddenModules(editingHidden);
    setHiddenGroups(editingHiddenGroups);
    setEditMode(false);
    setEditingHidden([]);
    setEditingHiddenGroups([]);
  }, [editingHidden, editingHiddenGroups, setHiddenModules, setHiddenGroups]);

  // Named layouts: what "Save current" captures (the Edit-menu working copy
  // while editing) and what switching to one writes back.
  const layoutSnapshot = useMemo<SidebarLayoutData>(
    () => ({
      hiddenModules: editMode ? editingHidden : hiddenModules,
      hiddenGroups: editMode ? editingHiddenGroups : hiddenGroups,
      pinned,
      menu: {
        order: menuLayout.order,
        groupOrder: menuLayout.groupOrder,
        userGroups: menuLayout.userGroups,
        modes: menuLayout.modes,
        activeMode: menuLayout.activeMode,
      },
      viewMode: isAdvanced ? 'advanced' : 'simple',
    }),
    [editMode, editingHidden, editingHiddenGroups, hiddenModules, hiddenGroups, pinned, menuLayout, isAdvanced],
  );

  const applyLayout = useCallback(
    (data: SidebarLayoutData) => {
      setHiddenModules(data.hiddenModules);
      setHiddenGroups(data.hiddenGroups);
      setEditingHidden(data.hiddenModules);
      setEditingHiddenGroups(data.hiddenGroups);
      setPinned(data.pinned.slice(0, MAX_PINNED));
      dispatchMenu({ type: 'replace', menu: data.menu });
      useViewModeStore.getState().setMode(data.viewMode);
    },
    [setHiddenModules, setHiddenGroups, dispatchMenu],
  );

  const toggleItemHidden = useCallback((route: string) => {
    setEditingHidden((prev) =>
      prev.includes(route) ? prev.filter((r) => r !== route) : [...prev, route],
    );
  }, []);

  // Flip a whole section's hidden state inside the working copy. Committed to
  // the store (and localStorage) only when the user hits Save.
  const toggleGroupHidden = useCallback((groupId: string) => {
    setEditingHiddenGroups((prev) =>
      prev.includes(groupId) ? prev.filter((g) => g !== groupId) : [...prev, groupId],
    );
  }, []);

  // Set used by the render loop to decide whether to hide a row. In edit
  // mode the user sees EVERYTHING (so they can re-enable items) — only
  // normal mode actually filters. The visual "muted" state is driven by
  // `editingHidden` so re-enabled rows visually un-mute immediately.
  const effectiveHidden = editMode ? [] : hiddenModules;
  // Same idea for whole sections: in normal mode a hidden group (its header
  // and every row) drops out entirely; in edit mode this is empty so the
  // group still renders — dimmed — and the user can switch it back on.
  const effectiveHiddenGroups = editMode ? [] : hiddenGroups;

  // Bottom admin/setup tiles (Settings, Users, Modules, Governance, Audit,
  // About). In edit mode we render every role-visible tile so hidden ones
  // can be toggled back on; in normal mode the ones the user hid drop out.
  // They share the same `hiddenModules` route list as the nav rows, so a
  // hidden tile counts toward the "{N} hidden" badge and the single
  // Save/Cancel gesture covers rows, sections and these tiles together.
  const visibleAdminGridItems = editMode
    ? roleVisibleAdminGridItems
    : roleVisibleAdminGridItems.filter((item) => !hiddenModules.includes(item.to));

  // "Edit menu" action tile — fills the slot the Audit Log tile vacated when
  // it moved into Settings. Clicking it opens the sidebar customiser in place
  // (the same edit gesture whose Save / Cancel controls appear below the nav
  // list). It is an action, not a route, so it carries `onClick` and a
  // non-routable `to` sentinel, and it is dropped in edit mode (you are
  // already editing). Slotted just before the About tile so the grid reads
  // Settings · Users · Edit menu · About.
  const editMenuGridItem: AdminGridItem = {
    labelKey: 'sidebar.edit_menu',
    to: '__edit_menu__',
    icon: Pencil,
    onClick: enterEditMode,
  };
  const adminGridWithEdit: AdminGridItem[] = useMemo(() => {
    if (editMode || footerPrefs.editMenu) return visibleAdminGridItems;
    const aboutIdx = visibleAdminGridItems.findIndex((item) => item.to === '/about');
    if (aboutIdx === -1) return [...visibleAdminGridItems, editMenuGridItem];
    return [
      ...visibleAdminGridItems.slice(0, aboutIdx),
      editMenuGridItem,
      ...visibleAdminGridItems.slice(aboutIdx),
    ];
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editMode, footerPrefs.editMenu, visibleAdminGridItems, enterEditMode]);

  // Module counter shown at the foot of the nav (before the "Add module"
  // tile): how many module rows are visible in the menu right now versus how
  // many the platform offers this user. "Total" counts every leaf menu row
  // (static + dynamically registered module rows) the user is allowed to see
  // (admin-only dev surfaces excluded for non-admins), regardless of whether
  // it is currently switched on or hidden. "Shown" applies the same normal-mode
  // visibility filter the nav render uses, so the pair updates live as modules
  // are enabled/disabled or hidden/shown via Edit menu. It intentionally
  // mirrors the predicate in the `navGroups.map` below; keep the two in step.
  // With a workspace every catalogue row sits either in the workspace or under
  // "More modules", so the count follows Advanced visibility. A closed "More
  // modules" counts the way a collapsed group always has: its rows are in the
  // menu one click away, and collapsing never changed this number. Counting
  // only what is on screen instead would not add up either, since the
  // workspace's tab rows (`/finance?tab=budgets`) are views of a module that
  // has its own row; they add nothing here.
  const moduleCounts = useMemo(() => {
    let total = 0;
    let shown = 0;
    for (const group of navGroups) {
      const groupHidden = hiddenGroups.includes(group.id);
      const groupHiddenInSimple = Boolean(group.hideInSimple) && !showAdvancedRows;
      const dynamicItems = getModuleNavItems(group.dynamicGroupKey ?? group.id).map((mi) => ({
        to: mi.to,
        moduleKey: navItemModuleId(mi),
        advancedOnly: mi.advancedOnly,
        adminOnly: false,
      }));
      const staticItems = group.items.map((it) => ({
        to: it.to,
        moduleKey: it.moduleKey,
        advancedOnly: it.advancedOnly,
        adminOnly: it.adminOnly,
      }));
      for (const item of [...staticItems, ...dynamicItems]) {
        // Admin-only rows are internal/dev surfaces, not product modules, so
        // they do not count toward the platform total for a regular user.
        if (item.adminOnly && userRole !== 'admin') continue;
        total += 1;
        const visible =
          !groupHidden &&
          !groupHiddenInSimple &&
          (!item.moduleKey || isModuleEnabled(item.moduleKey)) &&
          (!item.advancedOnly || showAdvancedRows) &&
          !isRouteBackendDisabled(item.to) &&
          !hiddenModules.includes(item.to) &&
          (!demoSet || isRowInDemo(item, demoSet));
        if (visible) shown += 1;
      }
    }
    return { total, shown };
    // `enabledModules` is a dep so the count reacts to enable/disable; it feeds
    // `isModuleEnabled` even though that function reference is stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showAdvancedRows, userRole, hiddenModules, hiddenGroups, enabledModules, isRouteBackendDisabled, demoSet]);

  // Custom-module request dialog — opens from the "Request a custom
  // module" CTA at the bottom of the nav (below the "+ Add module"
  // developer-guide tile). The dialog itself handles community vs
  // bespoke routing.
  const [customModuleOpen, setCustomModuleOpen] = useState(false);

  // Persist collapsed state to localStorage
  useEffect(() => {
    writeCollapsedState(collapsed);
  }, [collapsed]);

  // Persist pinned state to localStorage
  useEffect(() => {
    writePinned(pinned);
  }, [pinned]);

  const toggleGroup = useCallback((groupId: string) => {
    setCollapsed((prev) => ({ ...prev, [groupId]: !prev[groupId] }));
  }, []);

  // ── Product-tour reveal bridge ──────────────────────────────────────
  // The global tour spotlights rows that live inside collapsible groups
  // (e.g. "property" / "cad_bim_analytics"). Those groups are collapsed by
  // default — and some are hidden entirely in simple view — so the target
  // row is unmounted and the tour can't measure it. When the tour hits such
  // a step it dispatches `oe:tour-reveal` with the group id; we force that
  // group expanded and switch to advanced view if the group is gated behind
  // it, so the row mounts and the spotlight can latch on.
  useEffect(() => {
    const onReveal = (evt: Event) => {
      const raw = (evt as CustomEvent<{ groupId?: string }>).detail?.groupId;
      if (!raw) return;
      // Translate legacy tour group ids to the current redesigned ids.
      const groupId = canonicalGroupId(raw);
      setCollapsed((prev) => ({ ...prev, [groupId]: false }));
      // With a workspace every group already renders under "More modules", so
      // opening that is enough and the user keeps the mode they chose.
      if (workspaceActive) {
        setMoreOpen(true);
        return;
      }
      const group = navGroups.find((g) => g.id === groupId);
      if (group?.hideInSimple && useViewModeStore.getState().mode !== 'advanced') {
        // Shown for this session only: the tour pointing at a group is not the
        // user choosing Advanced, so nothing is saved.
        useViewModeStore.getState().revealAdvanced();
      }
    };
    window.addEventListener('oe:tour-reveal', onReveal);
    return () => window.removeEventListener('oe:tour-reveal', onReveal);
  }, [workspaceActive]);

  const togglePin = useCallback((route: string) => {
    setPinned((prev) => {
      if (prev.includes(route)) return prev.filter((p) => p !== route);
      if (prev.length >= MAX_PINNED) return prev; // silently cap at MAX_PINNED
      return [...prev, route];
    });
  }, []);

  const movePin = useCallback((route: string, delta: -1 | 1) => {
    setPinned((prev) => {
      const from = prev.indexOf(route);
      const to = from + delta;
      if (from < 0 || to < 0 || to >= prev.length) return prev;
      const next = prev.slice();
      [next[from], next[to]] = [next[to]!, next[from]!];
      return next;
    });
  }, []);

  // ── Two-key navigation shortcuts (G then X) ──────────────────────────
  // Modern-SaaS-style. We listen at document level for the leading
  // `G`, then within 1.5 s any single letter from `chordRoutes('menu')` fires
  // the matching navigation. Ignores all keystrokes that originate
  // from text fields so it doesn't conflict with form input.
  const firstKeyRef = useRef<string | null>(null);
  const firstKeyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    const clearFirst = () => {
      firstKeyRef.current = null;
      if (firstKeyTimerRef.current != null) {
        window.clearTimeout(firstKeyTimerRef.current);
        firstKeyTimerRef.current = null;
      }
    };

    const handler = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      const editable = (e.target as HTMLElement | null)?.isContentEditable;
      if (editable) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;

      // #153 guard — non-printable keys (Dead/Meta combos on certain layouts)
      // can land with `e.key === undefined`.
      const key = (e.key ?? '').toLowerCase();
      if (!key) return;

      if (firstKeyRef.current === 'g') {
        const route = chordRoutes('menu')[key];
        if (route) {
          e.preventDefault();
          // The dashboard chord must reach the dashboard even on fresh
          // installs — DashboardPage normally redirects to /onboarding
          // until the wizard is finished, but a deliberate chord nav
          // means "show me the dashboard now". Sentinel is read+cleared
          // by DashboardPage's first-launch effect.
          if (route === '/') {
            try {
              sessionStorage.setItem('oe_skip_onboarding_redirect', '1');
            } catch {
              /* storage unavailable */
            }
          }
          navigate(route);
        }
        clearFirst();
        return;
      }

      if (key === 'g') {
        firstKeyRef.current = 'g';
        firstKeyTimerRef.current = window.setTimeout(clearFirst, 1500);
      }
    };

    document.addEventListener('keydown', handler);
    return () => {
      document.removeEventListener('keydown', handler);
      clearFirst();
    };
  }, [navigate]);

  // Resolve pinned route strings into full NavItems (skipping any
  // routes that are no longer in the registry — e.g. a module the user
  // pinned earlier has been disabled, or hidden via the menu editor).
  // In edit mode we show the full pinned list so users can also see
  // them; in normal mode we drop hidden routes.
  const pinnedItems: NavItem[] = pinned
    .map((route) => PINNABLE_ITEMS[route])
    .filter((item): item is NavItem => Boolean(item))
    .filter((item) => !isRouteBackendDisabled(item.to))
    .filter((item) => editMode || !demoSet || isRowInDemo(item, demoSet))
    .filter((item) => editMode || !hiddenModules.includes(item.to));

  // Pick a single winning route for highlighting. Without this, both
  // `/bim` (parent) and `/bim/rules` (child) would render as "active"
  // because `/bim/rules` starts with `/bim/`. We hand the chosen
  // string down to every `SidebarItem` so only one row lights up. The rows
  // on screen that are not menu rows (a workspace's tab rows, a pinned tab
  // row) join the candidates, so `/contracts?tab=claims` lights its own row
  // rather than the Contracts row.
  const activeRoute = pickActiveRoute(location, [
    ...Object.keys(ALL_NAV_ITEMS),
    ...workspaceItems.map((item) => item.to),
    ...pinnedItems.map((item) => item.to),
  ]);

  // ── Auto-expand the group holding the active route ──────────────────
  // Every group is collapsed by default, so on navigation the user could
  // land on a page whose sidebar group is closed and lose their bearings.
  // When the active route belongs to a static group, force that group
  // open. We only ever expand (never collapse) here, so the user's manual
  // collapse of OTHER groups — and the persisted localStorage state — is
  // left untouched.
  useEffect(() => {
    if (!activeRoute) return;
    const groupId = GROUP_ID_BY_ROUTE[activeRoute];
    if (!groupId) return;
    setCollapsed((prev) => (prev[groupId] ? { ...prev, [groupId]: false } : prev));
    // A screen reached from search or a link that lives under "More modules"
    // opens it, for the same reason: the user sees where they are.
    if (workspaceActive && !workspaceRoutes.has(activeRoute)) setMoreOpen(true);
  }, [activeRoute, workspaceActive, workspaceRoutes]);

  // ── Project focus (in-place) ────────────────────────────────────────
  // When the active project has a setup profile with focus mode ON, the
  // sidebar keeps its ORIGINAL menu and ORIGINAL order — no separate
  // "project route" section is hoisted to the top. Instead, in place:
  //   • modules the project needs  → fully visible + a sequence number
  //   • modules it does not need   → smaller and de-emphasized (grey)
  //   • routes outside the profile → rendered normally (global nav
  //     never breaks).
  // No active project / no profile / focus mode OFF → `gate.active` is
  // false and every row renders exactly as the flat default.
  const { profile: activeProfile } = useActiveProjectProfile();
  const gate = buildModuleGate(activeProfile);
  // Running 1..N sequence assigned to project-needed rows as they
  // render top-to-bottom. Resets every render (component body re-runs),
  // so the numbers always read in visual order regardless of grouping.
  let routeSeq = 0;

  // Merge static items + dynamic module items for a group.
  // Most groups inject by their own `id`; `grp_reality` overrides
  // with `dynamicGroupKey: 'reality'`.
  //
  // Nothing reaches this path today, which is worth knowing before
  // debugging a module whose row will not appear. Every id in the
  // catalogue is `grp_*` and the only `dynamicGroupKey` is
  // `reality`, while the two manifests that declare navItems name
  // `tools` (sustainability) and `ai` (pipelines) — neither is a
  // group id in this catalogue, so both lists are dropped and both
  // rows are carried statically there instead. This comment used
  // to credit `oe_pointcloud` with injecting into `reality`; it is
  // backend-only and has no manifest here. The mechanism itself
  // works — a module publishing to a real `grp_*` id lands — it is
  // simply unused in-tree.
  const groupItems = (group: NavGroup): NavItem[] => {
    const dynamicItems: NavItem[] = getModuleNavItems(group.dynamicGroupKey ?? group.id)
      .filter((mi) => {
        return isModuleEnabled(navItemModuleId(mi));
      })
      .map((mi) => ({
        labelKey: mi.labelKey,
        to: mi.to,
        icon: mi.icon,
        moduleKey: navItemModuleId(mi),
        advancedOnly: mi.advancedOnly,
      }));
    // Pages of ZIP-installed modules; the server lists only loaded, enabled ones.
    const runtimeItems: NavItem[] = (runtimeUiEntries ?? [])
      .filter((e) => canonicalGroupId(e.group) === group.id)
      .map((e) => ({
        labelKey: `module_packages.nav.${e.module}`,
        defaultLabel: e.label,
        to: runtimeModuleRoute(e.module),
        icon: RUNTIME_MODULE_ICONS[e.icon] ?? RUNTIME_MODULE_ICONS.package!,
      }));
    const rows = [...group.items, ...dynamicItems, ...runtimeItems];
    return rows.length === 0 && group.emptyItem ? [group.emptyItem] : rows;
  };

  // The gates every row passes whatever the mode: module-enabled, admin and
  // backend state, and the menu editor. The mode gate (`advancedOnly`) is
  // applied by the caller, because a workspace row shows in Simple mode even
  // when its menu row is advanced-only; that is what a workspace is for.
  //
  // The menu keeps its original shape and order; project focus
  // never removes or reorders rows — it only annotates them
  // below. `adminOnly` items disappear for non-admin JWTs so
  // dev / internal surfaces (Architecture Map) don't clutter
  // a regular customer's sidebar — the route itself is also
  // wrapped in <AdminOnly> in App.tsx, so this is just keeping
  // the menu tidy.
  const passesRowGates = (item: NavItem): boolean =>
    // A company profile (picked in onboarding, or switched on the
    // Modules > Company Profiles tab) now shapes the menu: a row whose
    // `moduleKey` maps to a module the profile disabled drops out, so
    // the sidebar matches the profile the company chose. Core modules
    // are never disabled and `isModuleEnabled` is fail-open, so nothing
    // essential disappears, and any module can be switched back on from
    // the Modules page. In menu-edit mode we skip this gate so every row
    // stays reachable to toggle. The per-project focus gate below only
    // annotates rows with a sequence number; it never drops them.
    (editMode || !item.moduleKey || isModuleEnabled(item.moduleKey)) &&
    (!item.adminOnly || userRole === 'admin') &&
    // Backend-disabled gate - a System Module a company admin has
    // explicitly switched off on the System Modules admin tab hides
    // its sidebar route here so we never link to a broken/blank
    // surface. This is an admin control, not the onboarding profile.
    !isRouteBackendDisabled(item.to) &&
    // An open demo keeps the rows its cards cover; Edit menu still lists all.
    (editMode || !demoSet || isRowInDemo(item, demoSet)) &&
    // Menu-editor filter — in normal mode, drop user-hidden
    // rows; in edit mode `effectiveHidden` is empty so every
    // row renders (muted via the editingHidden state below).
    !effectiveHidden.includes(item.to);

  // A group's rows as the menu shows them, or an empty list when the group
  // is off screen. Under "More modules" the workspace's own rows are left out,
  // so no screen is listed twice.
  const visibleGroupItems = (group: NavGroup): NavItem[] => {
    // Hide entire group in simple mode if flagged
    if (group.hideInSimple && !showAdvancedRows) return [];
    // Menu-editor: a section the user has hidden drops out completely
    // (header + every row) in normal mode. In edit mode
    // `effectiveHiddenGroups` is empty, so the section still renders and
    // shows dimmed via `editingHiddenGroups` (see NavGroupSection) with
    // an eye control to switch it back on.
    if (effectiveHiddenGroups.includes(group.id)) return [];
    const rows = applyOrder(groupItems(group), menuLayout.order[group.id], (item) => item.to);
    return rows.filter(
      (item) =>
        passesRowGates(item) &&
        (!item.advancedOnly || showAdvancedRows) &&
        !workspaceRoutes.has(item.to) &&
        // Edit menu lists every row, so one left out here can still be found.
        (editMode || !notForProfile.has(item.to)),
    );
  };

  const visibleWorkspaceItems = workspaceItems.filter(passesRowGates);

  // The Learn card (videos and cases) is drawn apart from the group loop, at
  // the very top of the menu, whatever the mode; see `LearnSection`. Its rows
  // pass the same gates as any group's, and hiding it goes through
  // `hiddenGroups`, so it also counts toward the "{N} hidden" chip.
  const learnGroup = navGroups.find((group) => group.id === LEARN_GROUP_ID);
  const learnItems = learnGroup ? visibleGroupItems(learnGroup) : [];
  const learnLabel = learnGroup
    ? t(learnGroup.labelKey, { defaultValue: learnGroup.defaultLabel ?? learnGroup.id })
    : '';
  const loopGroups = applyOrder(
    navGroups.filter((group) => group.id !== LEARN_GROUP_ID),
    menuLayout.groupOrder,
    (group) => group.id,
  );
  // A work mode replaces the workspace and the groups with its own short
  // list; "More modules" still opens everything else underneath.
  const activeModeRoutes = modeItems(menuLayout, menuLayout.activeMode);
  const modeActive = activeModeRoutes != null;
  const modeRows = (activeModeRoutes ?? [])
    .map((route) => ALL_NAV_ITEMS[route])
    .filter((item): item is NavItem => item != null && passesRowGates(item) && !pinned.includes(item.to));
  // The public demo shows its own menu, the full-platform one included; groups made in
  // this browser stay out of it.
  const userGroupRows = (demoSet || demoServer ? [] : menuLayout.userGroups).map((group) => ({
    group,
    rows: group.items
      .map((route) => ALL_NAV_ITEMS[route])
      .filter((item): item is NavItem => item != null && passesRowGates(item)),
  }));
  const railFlyouts = iconified && menuLayout.rail === 'rail';
  // Hidden, the card folds into a graduation cap in the top bar
  // (`LearnTopBarButton`), and a ghost of the cap flies there so the reader
  // sees where it went. The start is measured before the card unmounts.
  const hideLearn = () => {
    const from = anchorRect('sidebar');
    setGroupHidden(LEARN_GROUP_ID, true);
    flyLearn(from, 'topbar', '[data-testid="header-learn-restore"]');
    addToast(
      {
        type: 'info',
        title: t('sidebar.learn.hidden_toast', { defaultValue: 'Video guides and use cases are hidden' }),
        message: t('sidebar.learn.hidden_toast_body_topbar', {
          defaultValue: 'They are now behind the graduation cap in the top bar. One click there brings them back.',
        }),
        action: {
          label: t('common.undo', { defaultValue: 'Undo' }),
          onClick: () => {
            const back = anchorRect('topbar');
            setGroupHidden(LEARN_GROUP_ID, false);
            flyLearn(back, 'sidebar');
          },
        },
      },
      { duration: 8000 },
    );
  };
  // Edit mode opens "More modules" so a row hidden in there can be found and
  // switched back on.
  const moreExpanded = moreOpen || editMode;
  // Switched on by the person (Design): stays in view next to a workspace or work mode.
  const groupsOnScreen = !(workspaceActive || modeActive)
    ? loopGroups
    : loopGroups.filter((group) => group.keepInView || moreExpanded);
  const moreCount = workspaceActive || modeActive
    ? loopGroups.filter((group) => !group.keepInView).reduce((sum, group) => sum + visibleGroupItems(group).length, 0)
    : 0;

  // Local usage counts feed the suggestion card; nothing changes until Accept.
  useEffect(() => {
    if (activeRoute && ALL_NAV_ITEMS[activeRoute]) recordMenuVisit(activeRoute);
  }, [activeRoute, recordMenuVisit]);
  const menuSuggestion =
    editMode || iconified
      ? undefined
      : suggestMenuChanges({
          usage: menuUsage,
          now: Date.now(),
          visibleRoutes: loopGroups.flatMap((group) => visibleGroupItems(group).map((item) => item.to)),
          pinned,
          maxPinned: MAX_PINNED,
          keep: PACK_MENU_KEEP_ROUTES,
        })[0];
  const acceptMenuSuggestion = () => {
    if (!menuSuggestion) return;
    if (menuSuggestion.kind === 'hide') setHiddenModules([...hiddenModules, menuSuggestion.route]);
    else togglePin(menuSuggestion.route);
    dismissMenuSuggestion(menuSuggestion.key);
  };

  const renderRow = (item: NavItem, i: number) => renderRowAs(item, i, iconified);
  const renderRowAs = (item: NavItem, i: number, iconified: boolean) => {
    // In-place project-focus annotation (no reorder):
    //   g === null      → route not profile-constrained →
    //                      render exactly as the default.
    //   g.enabled       → project needs it → sequence #.
    //   g.enabled false → not needed → smaller + greyed.
    const g =
      gate.active && !iconified ? gate.byRoute(item.to) : null;
    const notNeeded = g != null && !g.enabled;
    const needed = g != null && g.enabled;
    const seq = needed ? (routeSeq += 1) : null;
    // No opacity dimming: every visible nav row renders at full
    // strength. Modules that are empty for the current project or
    // outside the project focus are no longer greyed out, since
    // the faded rows read as broken or disabled rather than as a
    // hint. Project focus still annotates needed rows with a
    // sequence number and keeps them compact.
    return (
      <li
        key={item.to}
        className="oe-stagger"
        style={{ animationDelay: `${i * 18}ms` }}
      >
        <SidebarItem
          item={item}
          label={(item.label ?? t(item.labelKey, { defaultValue: item.defaultLabel }))}
          onClick={onClose}
          badge={badgeMap[item.to]}
          seq={seq}
          compact={notNeeded || menuDensity === 'compact'}
          description={menuDensity === 'descriptions' ? rowDescription(item, t) : undefined}
          isPinned={pinned.includes(item.to)}
          onTogglePin={togglePin}
          activeRoute={activeRoute}
          iconified={iconified}
          editMode={editMode}
          isItemHidden={editingHidden.includes(item.to)}
          onToggleHidden={toggleItemHidden}
          onRowMenu={openRowMenu}
        />
      </li>
    );
  };

  // "Customize menu": one button that lives either at the top of the menu or in
  // the bottom panel; a small arrow beside it moves it between the two.
  const renderCustomize = (place: 'top' | 'bottom') => {
    if (editMode) return null;
    const label = t('menu_studio.customize', { defaultValue: 'Customize menu' });
    const moveLabel =
      place === 'top'
        ? t('sidebar.customize_move_down', { defaultValue: 'Move this button to the bottom panel' })
        : t('sidebar.customize_move_up', { defaultValue: 'Move this button to the top of the menu' });
    const MoveIcon = place === 'top' ? ArrowDownToLine : ArrowUpToLine;
    const open = () => openMenuStudio(companyMenu.canPublish ? 'company' : 'mine');
    if (iconified) {
      return (
        <div className={clsx('flex justify-center', place === 'top' ? 'pb-2' : 'pt-2')}>
          <button
            type="button"
            onClick={open}
            data-testid="sidebar-customize-menu"
            title={label}
            aria-label={label}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-oe-blue/30 bg-oe-blue/10 text-oe-blue hover:bg-oe-blue hover:text-white transition-colors"
          >
            <SlidersHorizontal size={14} strokeWidth={2} aria-hidden />
          </button>
        </div>
      );
    }
    return (
      <div
        data-testid={`sidebar-customize-${place}`}
        className={clsx(
          'group/customize flex items-stretch rounded-xl border border-oe-blue/25 bg-gradient-to-br from-oe-blue/10 via-oe-blue/5 to-transparent transition-colors hover:border-oe-blue/50',
          place === 'top' ? 'mb-2' : 'mt-2',
        )}
      >
        <button
          type="button"
          onClick={open}
          data-testid="sidebar-customize-menu"
          className="flex min-w-0 flex-1 items-center gap-2.5 rounded-l-xl px-2.5 py-2 text-left"
        >
          <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-oe-blue text-white shadow-sm">
            <SlidersHorizontal size={14} strokeWidth={2} aria-hidden />
          </span>
          <span className="min-w-0 flex-1">
            <span className="block text-xs font-semibold leading-tight text-content-primary">{label}</span>
            {place === 'top' && (
              <span className="mt-0.5 block truncate text-2xs leading-tight text-content-tertiary">
                {t('sidebar.customize_hint', { defaultValue: 'Choose and arrange your modules' })}
              </span>
            )}
          </span>
        </button>
        <button
          type="button"
          onClick={() => moveCustomize(place === 'top')}
          data-testid={`sidebar-customize-move-${place === 'top' ? 'down' : 'up'}`}
          title={moveLabel}
          aria-label={moveLabel}
          className="flex w-8 shrink-0 items-center justify-center rounded-r-xl border-l border-oe-blue/15 text-content-tertiary hover:bg-oe-blue/10 hover:text-oe-blue transition-colors"
        >
          <MoveIcon size={14} strokeWidth={2} aria-hidden />
        </button>
      </div>
    );
  };

  return (
    <aside
      data-tour="sidebar"
      data-testid="app-sidebar"
      className="oe-sidebar relative flex h-full w-sidebar flex-col bg-surface-primary"
      style={{
        // Right-edge depth — 1px hairline + a soft 12px fade. Replaces
        // the hard `border-r border-border-light` for a modern-SaaS
        // feel: definition without rigidity.
        boxShadow:
          '1px 0 0 rgba(15, 23, 42, 0.05), 4px 0 12px -8px rgba(15, 23, 42, 0.06)',
      }}
    >
      {/* Page-scoped CSS — sidebar-only animations. Defined inline to
          keep this component fully self-contained. */}
      <style>{`
        @keyframes oeStaggerIn {
          0%   { opacity: 0; transform: translateY(-4px); }
          100% { opacity: 1; transform: translateY(0); }
        }
        .oe-sidebar .oe-stagger {
          animation: oeStaggerIn 220ms cubic-bezier(0.2, 0.8, 0.2, 1) backwards;
        }
        /* Hover-arrow: a subtle right-pointing chevron that fades in
           on hover - hints "click to navigate" without taking space
           when idle. The opacity transition keeps the layout stable. */
        .oe-sidebar a .oe-hover-arrow {
          opacity: 0;
          transform: translateX(-4px);
          transition: opacity 0.18s ease, transform 0.18s ease;
        }
        .oe-sidebar a:hover .oe-hover-arrow,
        .oe-sidebar a:focus-visible .oe-hover-arrow {
          opacity: 0.55;
          transform: translateX(0);
        }
        /* Pin button on items - invisible until item is hovered, then
           fades in from the right. Click does not navigate (handled by
           preventDefault + stopPropagation in the handler). */
        .oe-sidebar a .oe-pin-btn {
          opacity: 0;
          transition: opacity 0.18s ease, color 0.18s ease;
        }
        .oe-sidebar a:hover .oe-pin-btn,
        .oe-sidebar a:focus-within .oe-pin-btn,
        .oe-sidebar a .oe-pin-btn[data-pinned="true"] {
          opacity: 1;
        }
      `}</style>

      {/* Logo + mobile close button. The desktop collapse/expand
          toggle lives as a floating pill on the right edge — see the
          <CollapseTab/> right below — not in the header. */}
      <div
        className={clsx(
          'relative flex h-header items-center px-5',
          iconified ? 'justify-center px-0' : 'justify-between',
        )}
      >
        {/* Brand block — white-labellable. When the user has set a
            custom logo or company name (via the pencil-on-hover edit
            affordance), this renders their brand large with a small
            "powered by OpenConstructionERP" attribution beneath. */}
        <CustomBranding iconified={iconified} />
        {!iconified && onClose && (
          <button
            onClick={onClose}
            className="lg:hidden flex h-7 w-7 min-h-[44px] min-w-[44px] items-center justify-center rounded-lg text-content-tertiary hover:bg-surface-secondary hover:text-content-primary transition-colors"
            aria-label={t('common.close')}
          >
            <X size={16} />
          </button>
        )}
      </div>

      {/* Floating collapse/expand tab — pill-shaped, half-protruding
          from the right edge of the sidebar at vertical centre.
          Desktop-only (mobile uses overlay drawer with its own X).
          Same button toggles both directions; the chevron flips to
          show which way the click will move the panel. */}
      <button
        onClick={toggleIconified}
        aria-label={
          iconified
            ? t('sidebar.expand', { defaultValue: 'Expand sidebar' })
            : t('sidebar.collapse', { defaultValue: 'Collapse sidebar' })
        }
        title={
          iconified
            ? t('sidebar.expand', { defaultValue: 'Expand sidebar' })
            : t('sidebar.collapse', { defaultValue: 'Collapse sidebar' })
        }
        className={clsx(
          // Position: vertical centre, sitting on the outer border with
          // half its width protruding into the main content area.
          // LTR → outer = right; RTL → outer = left.
          'hidden lg:flex absolute top-1/2 z-10',
          isRTL ? 'left-0' : 'right-0',
          // Size + shape: tall pill, narrow.
          'h-12 w-5 items-center justify-center rounded-full',
          // Surface: clean white with a subtle ring; hover lifts to the
          // brand colour. Smooth transition on both background and the
          // chevron rotation, so the toggle feels intentional.
          'border border-border-light bg-surface-primary text-content-tertiary shadow-sm',
          'hover:border-oe-blue hover:bg-oe-blue hover:text-white hover:shadow-md hover:shadow-oe-blue/20',
          'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
          'transition-all duration-200 ease-oe',
        )}
        style={{
          // Manual translate: Tailwind has no logical translate-x, so
          // we compose Y-centre and X-protrude in one transform.
          // RTL flips the X sign so the pill still protrudes outward.
          transform: isRTL
            ? 'translateY(-50%) translateX(-50%)'
            : 'translateY(-50%) translateX(50%)',
        }}
      >
        <ChevronRight
          size={12}
          strokeWidth={2.5}
          className={clsx(
            'transition-transform duration-200 ease-oe',
            // The chevron always points in the direction the click will
            // move the panel. In RTL the outward direction flips, so
            // the rotation logic flips too.
            isRTL
              ? iconified
                ? 'rotate-180'
                : 'rotate-0'
              : iconified
                ? 'rotate-0'
                : 'rotate-180',
          )}
        />
      </button>

      {/* Search-as-jumper — modern-SaaS-style. Triggers the existing global
          semantic-search palette. Keeps the visible affordance for
          users who don't know the ⌘K shortcut, while still surfacing
          it for those who do. When iconified, collapses to a single
          icon button — the ⌘K shortcut still works regardless. */}
      <div className={clsx('pt-1 pb-1', iconified ? 'px-2 flex justify-center' : 'px-3')}>
        <button
          type="button"
          onClick={() => openSearch()}
          className={clsx(
            'group flex items-center gap-2 rounded-md border border-border-light bg-surface-secondary/60 text-xs text-content-tertiary hover:border-content-quaternary/30 hover:bg-surface-secondary hover:text-content-secondary transition-colors',
            iconified ? 'h-8 w-8 justify-center' : 'w-full px-2.5 py-1.5',
          )}
          aria-label={t('common.search', { defaultValue: 'Search' })}
          title={iconified ? t('common.search', { defaultValue: 'Search' }) : undefined}
        >
          <Search size={14} strokeWidth={1.75} className="shrink-0" />
          {!iconified && (
            <>
              <span className="truncate">
                {t('common.search', { defaultValue: 'Search' })}
              </span>
              <kbd className="ms-auto hidden sm:inline-flex items-center gap-0.5 rounded border border-border-light bg-surface-primary px-1 py-px text-2xs font-medium text-content-quaternary group-hover:text-content-tertiary">
                ⌘K
              </kbd>
            </>
          )}
        </button>
      </div>

      {!iconified && (
        <MenuModeBar
          mode={menuLayout.activeMode}
          onMode={(mode) => dispatchMenu({ type: 'setMode', mode })}
          onArrange={() => setOrganizerOpen(true)}
        />
      )}
      {menuSuggestion && ALL_NAV_ITEMS[menuSuggestion.route] && (
        <MenuSuggestionCard
          suggestion={menuSuggestion}
          label={t(ALL_NAV_ITEMS[menuSuggestion.route]!.labelKey, {
            defaultValue: ALL_NAV_ITEMS[menuSuggestion.route]!.defaultLabel,
          })}
          onAccept={acceptMenuSuggestion}
          onDismiss={() => dismissMenuSuggestion(menuSuggestion.key)}
        />
      )}
      {organizerOpen && (
        <MenuOrganizer
          groups={loopGroups.map((group) => ({
            id: group.id,
            label: t(group.labelKey, { defaultValue: group.defaultLabel ?? group.id }),
            items: applyOrder(groupItems(group), menuLayout.order[group.id], (item) => item.to).map((item) => ({
              to: item.to,
              label: (item.label ?? t(item.labelKey, { defaultValue: item.defaultLabel })),
            })),
          }))}
          allItems={Object.values(ALL_NAV_ITEMS)
            .filter(passesRowGates)
            .map((item) => ({ to: item.to, label: (item.label ?? t(item.labelKey, { defaultValue: item.defaultLabel })) }))}
          onClose={() => setOrganizerOpen(false)}
        />
      )}

      {/* Main navigation — grouped with collapsible headers.
          role="navigation" + aria-label make this an addressable
          landmark for screen readers; previously the sidebar was just
          a div soup with no landmark, so AT users could not jump to
          the nav region (WCAG 2.4.1 + 1.3.1, Round 2 Wave D audit). */}
      <nav
        role="navigation"
        aria-label={t('sidebar.main_navigation', { defaultValue: 'Main navigation' })}
        className={clsx(
          'flex-1 overflow-y-auto pt-2 pb-3',
          iconified ? 'px-2' : 'px-3',
        )}
        data-engine="cwicr"
      >
        {!customizeAtBottom && renderCustomize('top')}
        {/* Learn: videos and cases, above everything else, Pinned included.
            Hidden from its own header into a cap in the top bar, and restored
            from there. */}
        {learnGroup && learnItems.length > 0 && (
          <LearnSection
            label={learnLabel}
            iconified={iconified}
            editMode={editMode}
            isGroupHidden={editingHiddenGroups.includes(LEARN_GROUP_ID)}
            onHide={hideLearn}
            onToggleGroupHidden={() => toggleGroupHidden(LEARN_GROUP_ID)}
          >
            <ul className="space-y-px">{learnItems.map(renderRow)}</ul>
          </LearnSection>
        )}
        {/* Pinned section — appears at the top when the user has
            pinned at least one item. No collapsible chevron; just a
            small label + the pinned items in their stored order. */}
        {pinnedItems.length > 0 && (
          <div className="mb-2">
            {!iconified && (
              <div className="mt-2 mb-0.5 flex items-center gap-1.5 px-2.5">
                <Pin size={9} strokeWidth={2.25} className="text-content-quaternary" />
                <span className="text-2xs font-medium uppercase tracking-wider text-content-tertiary">
                  {t('nav.pinned', { defaultValue: 'Pinned' })}
                </span>
              </div>
            )}
            <ul className="space-y-px">
              {pinnedItems.map((item, i) => (
                <li
                  key={item.to}
                  className={`oe-stagger ${editMode && !iconified ? 'flex items-center gap-0.5' : ''}`}
                  style={{ animationDelay: `${i * 18}ms` }}
                >
                  <div className="min-w-0 flex-1">
                    <SidebarItem
                      item={item}
                      label={(item.label ?? t(item.labelKey, { defaultValue: item.defaultLabel }))}
                      onClick={onClose}
                      badge={badgeMap[item.to]}
                      isPinned={true}
                      onTogglePin={togglePin}
                      activeRoute={activeRoute}
                      iconified={iconified}
                      editMode={editMode}
                      isItemHidden={editingHidden.includes(item.to)}
                      onToggleHidden={toggleItemHidden}
                      onRowMenu={openRowMenu}
                    />
                  </div>
                  {editMode && !iconified && pinnedItems.length > 1 && (
                    <div className="flex shrink-0 flex-col" data-testid="pinned-reorder">
                      {([-1, 1] as const).map((delta) => {
                        const label = t(delta < 0 ? 'nav.pinned_move_up' : 'nav.pinned_move_down', {
                          defaultValue: delta < 0 ? 'Move {{item}} up' : 'Move {{item}} down',
                          item: (item.label ?? t(item.labelKey, { defaultValue: item.defaultLabel })),
                        });
                        const edge = delta < 0 ? i === 0 : i === pinnedItems.length - 1;
                        return (
                          <button
                            key={delta}
                            type="button"
                            disabled={edge}
                            onClick={() => movePin(item.to, delta)}
                            aria-label={label}
                            title={label}
                            className="flex h-3.5 w-5 items-center justify-center rounded text-content-tertiary hover:bg-surface-secondary hover:text-content-primary disabled:opacity-30"
                          >
                            {delta < 0 ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
                          </button>
                        );
                      })}
                    </div>
                  )}
                </li>
              ))}
            </ul>
            {iconified && (
              <div className="my-2 mx-auto h-px w-6 bg-border-light" aria-hidden />
            )}
          </div>
        )}
        {/* Workspace: the rows the user's company profile chose, in its
            order, as one flat list. A workspace is a sequence (the monthly
            billing cycle for a general contractor), so it is not spread
            across the thematic groups below. */}
        {userGroupRows.map(({ group, rows }) =>
          rows.length === 0 ? null : (
            <div key={`user:${group.id}`} data-testid="sidebar-user-group">
              <NavGroupSection
                label={group.label}
                isCollapsed={collapsed[`user:${group.id}`] ?? false}
                onToggle={() => toggleGroup(`user:${group.id}`)}
                iconified={iconified}
              >
                <ul className="space-y-px">{rows.map(renderRow)}</ul>
              </NavGroupSection>
            </div>
          ),
        )}
        {modeActive && modeRows.length > 0 && (
          <div data-testid="sidebar-mode">
            <NavGroupSection
              label={t(`menu_layout.mode_${menuLayout.activeMode}`, { defaultValue: menuLayout.activeMode })}
              isCollapsed={collapsed['mode'] ?? false}
              onToggle={() => toggleGroup('mode')}
              iconified={iconified}
            >
              <ul className="space-y-px">{modeRows.map(renderRow)}</ul>
            </NavGroupSection>
          </div>
        )}
        {workspaceActive && !modeActive && workspace && visibleWorkspaceItems.length > 0 && (
          <div data-testid="sidebar-workspace">
            <NavGroupSection
              label={t(workspace.labelKey, { defaultValue: workspace.defaultLabel })}
              description={
                companyMenu.workspace
                  ? t('menu_studio.sidebar_hint', {
                      defaultValue: 'Set up for your company in Menu Studio. Every other screen is under More modules.',
                    })
                  : t('sidebar.workspace_hint', {
                      defaultValue: 'Picked for your company profile. Every other screen is under More modules.',
                    })
              }
              isCollapsed={collapsed[`workspace:${workspace.presetKey}`] ?? false}
              onToggle={() => toggleGroup(`workspace:${workspace.presetKey}`)}
              iconified={iconified}
            >
              <ul className="space-y-px">
                {visibleWorkspaceItems.flatMap((item, i) => {
                  // A heading above the first row of each section that is on
                  // screen. A section whose rows are all gated out gets none.
                  const section = workspaceSections?.get(item.to);
                  const previous = i > 0 ? workspaceSections?.get(visibleWorkspaceItems[i - 1]!.to) : undefined;
                  const row = renderRow(item, i);
                  if (!section || section === previous || iconified) return [row];
                  return [
                    <li
                      key={`section:${section.id}`}
                      role="presentation"
                      data-testid={`sidebar-workspace-section-${section.id}`}
                      // Sentence case as written, not CSS uppercase: that maps
                      // the Turkish dotless and dotted i wrongly unless the
                      // document language is set to match.
                      className="px-2.5 pb-0.5 pt-2.5 text-2xs font-semibold text-content-quaternary"
                    >
                      {section.label ?? t(section.labelKey, { defaultValue: section.defaultLabel })}
                    </li>,
                    row,
                  ];
                })}
              </ul>
            </NavGroupSection>
          </div>
        )}
        {/* "More modules": every other screen, in the groups Advanced mode
            shows, revealed in place under the workspace. Switching the whole
            menu to Advanced was the other way to offer the rest, and it is
            the worse one for somebody new: the workspace would drown in the
            full catalogue and the way back is a setting they have not met. */}
        {(workspaceActive || modeActive) && moreCount > 0 && (
          <div className={clsx('mt-3', iconified ? 'flex justify-center' : '')}>
            <button
              type="button"
              onClick={() => setMoreOpen((open) => !open)}
              aria-expanded={moreExpanded}
              data-testid="sidebar-more-modules"
              title={t('sidebar.more_modules_hint', {
                defaultValue: 'Every other screen, in the same groups as Advanced mode',
              })}
              aria-label={iconified ? t('sidebar.more_modules', { defaultValue: 'More modules' }) : undefined}
              className={clsx(
                'flex items-center rounded-lg border border-border-light bg-surface-secondary/30 text-content-secondary',
                'hover:border-content-tertiary hover:bg-surface-secondary hover:text-content-primary transition-colors',
                'focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-oe-blue/40',
                iconified ? 'h-8 w-8 justify-center' : 'w-full gap-2 px-2.5 py-1.5',
              )}
            >
              <LayoutGrid size={14} strokeWidth={2} className="shrink-0 text-content-tertiary" aria-hidden />
              {!iconified && (
                <>
                  <span className="min-w-0 flex-1 truncate text-left text-xs font-medium">
                    {t('sidebar.more_modules', { defaultValue: 'More modules' })}
                  </span>
                  <span className="shrink-0 text-2xs tabular-nums text-content-tertiary">{moreCount}</span>
                  <ChevronDown
                    size={12}
                    strokeWidth={2}
                    className={clsx(
                      'shrink-0 text-content-quaternary transition-transform duration-200',
                      !moreExpanded && '-rotate-90',
                    )}
                    aria-hidden
                  />
                </>
              )}
            </button>
          </div>
        )}
        {packageState?.focus_pack && (
          <div className={clsx('mt-2', iconified ? 'flex justify-center' : '')}>
            <Link
              to="/packs/focus#more-modules"
              data-testid="sidebar-pack-hidden-modules"
              aria-label={iconified ? t('packs.focus_more', { defaultValue: 'Show more modules' }) : undefined}
              className={clsx(
                'flex items-center rounded-lg border border-dashed border-border-light text-content-secondary',
                'hover:border-content-tertiary hover:bg-surface-secondary hover:text-content-primary transition-colors',
                iconified ? 'h-8 w-8 justify-center' : 'w-full gap-2 px-2.5 py-1.5',
              )}
            >
              <Plus size={14} strokeWidth={2} className="shrink-0 text-content-tertiary" aria-hidden />
              {!iconified && (
                <span className="min-w-0 flex-1 truncate text-left text-xs font-medium">
                  {t('packs.focus_more', { defaultValue: 'Show more modules' })}
                </span>
              )}
            </Link>
          </div>
        )}
        {/* Project focus is applied IN PLACE inside the original groups
            below — there is NO separate "project route" section and no
            reordering. Each row is only annotated: needed → sequence
            number; not needed → smaller + greyed; unconstrained → as
            default. Focus OFF / no profile → every row is default. */}
        {groupsOnScreen.map((group) => {
          const visibleItems = visibleGroupItems(group);

          // Skip group if no visible items. In normal mode this means
          // "every item in this group is user-hidden or unavailable" —
          // so the group header itself disappears (per spec). In edit
          // mode `effectiveHidden` is empty, so users can always reach
          // any group to re-enable rows inside it.
          if (visibleItems.length === 0) return null;

          const isCollapsed = collapsed[group.id] ?? false;

          if (railFlyouts) {
            const FirstIcon = visibleItems[0]!.icon;
            return (
              <RailFlyoutGroup
                key={group.id}
                label={t(group.labelKey, { defaultValue: group.defaultLabel ?? group.id })}
                icon={<FirstIcon size={16} strokeWidth={1.75} aria-hidden />}
              >
                <ul className="space-y-px">{visibleItems.map((item, i) => renderRowAs(item, i, false))}</ul>
              </RailFlyoutGroup>
            );
          }

          return (
            <Fragment key={group.id}>
              {group.separator && (
                <div
                  className="my-3 mx-auto h-px w-10/12 bg-border-light"
                  aria-hidden
                />
              )}
            <NavGroupSection
              label={t(group.labelKey, { defaultValue: group.defaultLabel ?? group.id })}
              description={
                group.descriptionKey
                  ? t(group.descriptionKey, {
                      defaultValue: group.defaultDescription ?? '',
                    })
                  : undefined
              }
              isCollapsed={isCollapsed}
              onToggle={() => toggleGroup(group.id)}
              iconified={iconified}
              brand={group.brand}
              editMode={editMode}
              isGroupHidden={editingHiddenGroups.includes(group.id)}
              onToggleGroupHidden={() => toggleGroupHidden(group.id)}
            >
              <ul className="space-y-px">{visibleItems.map(renderRow)}</ul>
            </NavGroupSection>
            </Fragment>
          );
        })}
        {/* Menu editor controls — sit just above the add-module tiles.
             Iconified mode hides this row entirely (no room for text and the
             editor is mouse-driven on the visible labels anyway). The "Edit
             menu" entry point now lives in the admin grid tile below, so in
             normal mode this row only surfaces a "{N} hidden — show" restore
             chip when the user has hidden something; otherwise it renders
             nothing. In edit mode the row holds the Save / Cancel controls. */}
        {/* Normal-mode restore chip: a single "{N} hidden — show" control that
             reopens the editor so hidden items can be switched back on. The
             Save / Cancel controls for edit mode are NOT here - they live in a
             pinned bar directly beneath the "Edit menu" tile below (see the
             admin grid), so the user always finds them without scrolling to
             the end of the module list. */}
        {!iconified && !editMode && hiddenRowCount + hiddenGroups.length > 0 && (
          <div className="pt-3 pb-1 px-3">
            <button
              type="button"
              onClick={enterEditMode}
              className="flex w-full items-center justify-center gap-1.5 rounded-lg border border-dashed border-border-light bg-surface-secondary/30 px-2.5 py-1.5 text-2xs font-medium text-content-secondary hover:border-content-tertiary hover:bg-surface-secondary hover:text-content-primary transition-colors"
              title={t('sidebar.show_hidden', { defaultValue: 'Show hidden' })}
            >
              <Eye size={12} strokeWidth={2} />
              <span>
                {t('sidebar.hidden_count', {
                  defaultValue: '{{count}} hidden',
                  count: hiddenRowCount + hiddenGroups.length,
                })}
              </span>
            </button>
          </div>
        )}
        {/* Module counter — a small live "{shown} of {total} modules" chip
             right before the Add-module tile, so a user can see at a glance
             how many modules are open in this menu and how many the platform
             offers in total. Updates automatically as modules are enabled /
             disabled or hidden / shown. Iconified mode shows a compact
             "shown/total" so the number is never lost. */}
        <div className={clsx('pt-2 pb-0.5', iconified ? 'px-1' : 'px-3')}>
          <div
            className={clsx(
              'flex items-center justify-center rounded-lg bg-surface-secondary/40 text-content-secondary',
              iconified ? 'px-1 py-1 gap-0.5' : 'gap-1.5 px-2.5 py-1.5',
            )}
            title={t('sidebar.module_count_title', {
              defaultValue: '{{shown}} of {{total}} modules are shown in this menu',
              shown: moduleCounts.shown,
              total: moduleCounts.total,
            })}
          >
            <Boxes
              size={iconified ? 13 : 12}
              strokeWidth={2}
              className="shrink-0 text-content-tertiary"
              aria-hidden
            />
            {iconified ? (
              <span className="text-2xs font-semibold tabular-nums leading-none text-content-secondary">
                {moduleCounts.shown}/{moduleCounts.total}
              </span>
            ) : (
              <span className="text-2xs font-medium tabular-nums">
                <span className="font-semibold text-content-primary">{moduleCounts.shown}</span>
                <span className="text-content-tertiary"> / {moduleCounts.total} </span>
                {t('sidebar.module_count_label', { defaultValue: 'modules' })}
              </span>
            )}
            {/* Manage-modules shortcut — a small gear button immediately to the
                 right of the "{shown} / {total} modules" count that jumps to the
                 Modules settings page, where modules can be switched on / off.
                 Hidden in iconified mode where horizontal room is tight. */}
            {!iconified && (
              <NavLink
                to="/modules"
                onClick={onClose}
                title={t('sidebar.manage_modules', { defaultValue: 'Manage modules' })}
                aria-label={t('sidebar.manage_modules', { defaultValue: 'Manage modules' })}
                className="ml-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-md text-content-tertiary hover:bg-surface-secondary hover:text-content-primary transition-colors"
              >
                <Settings size={12} strokeWidth={2} aria-hidden />
              </NavLink>
            )}
          </div>
        </div>
        {/* Add-a-module CTA — dashed-border tile with a plus icon. Sits at
             the very end of the main nav groups so it reads as "keep going,
             there's more — build your own". Navigates into the in-app
             developer guide rather than to the marketplace, which gives
             contributors a clearer first step. When iconified, shrinks
             to a centred icon-only square — the dashed border still
             signals "add something". */}
        <div className={clsx('pt-2 pb-1', iconified ? 'px-0 flex justify-center' : 'px-3')}>
          <NavLink
            to="/modules/developer-guide"
            onClick={onClose}
            title={iconified ? t('nav.add_module', { defaultValue: 'Add module' }) : undefined}
            className={clsx(
              'group flex items-center rounded-lg border border-dashed border-oe-blue/40 bg-gradient-to-br from-oe-blue/5 via-transparent to-blue-50/40 dark:from-oe-blue/10 dark:via-transparent dark:to-slate-900/30 hover:border-oe-blue hover:from-oe-blue/10 hover:shadow-sm transition-all',
              iconified ? 'h-9 w-9 justify-center' : 'gap-2 px-2.5 py-2',
            )}
          >
            <span className="shrink-0 flex h-7 w-7 items-center justify-center rounded-md bg-oe-blue/10 text-oe-blue group-hover:bg-oe-blue group-hover:text-white transition-colors">
              <Plus size={14} strokeWidth={2.5} />
            </span>
            {!iconified && (
              <span className="min-w-0 flex-1">
                <span className="block text-xs font-semibold text-content-primary leading-tight">
                  {t('nav.add_module', { defaultValue: 'Add module' })}
                </span>
                <span className="block text-2xs text-content-tertiary leading-tight mt-0.5 truncate">
                  {t('nav.add_module_hint', { defaultValue: 'Build your own · developer guide' })}
                </span>
              </span>
            )}
          </NavLink>
        </div>
        {/* Request-a-custom-module CTA — second dashed tile, purple
             accent, opens a popup instead of navigating. The popup
             routes the request to two destinations depending on the
             user's choice:
               • "Could help others too"  → community / GitHub backlog
                 → ends up in a future open-source release.
               • "Only for my company"    → private / bespoke quote
                 → DDC team replies with scope + price.
             We keep this distinct from the developer-guide tile above
             on purpose: contributors who want to build a module
             themselves use the guide; users who want us to build it
             for them use this dialog. */}
        <div className={clsx('pt-1 pb-3', iconified ? 'px-0 flex justify-center' : 'px-3')}>
          <button
            type="button"
            onClick={() => {
              setCustomModuleOpen(true);
              onClose?.();
            }}
            title={
              iconified
                ? t('nav.request_custom_module', { defaultValue: 'Request a custom module' })
                : undefined
            }
            className={clsx(
              'group flex items-center rounded-lg border border-dashed border-purple-400/40 bg-gradient-to-br from-purple-500/5 via-transparent to-purple-50/40 dark:from-purple-500/10 dark:via-transparent dark:to-slate-900/30 hover:border-purple-500 hover:from-purple-500/10 hover:shadow-sm transition-all text-left',
              iconified ? 'h-9 w-9 justify-center' : 'w-full gap-2 px-2.5 py-2',
            )}
            aria-haspopup="dialog"
            aria-expanded={customModuleOpen}
          >
            <span className="shrink-0 flex h-7 w-7 items-center justify-center rounded-md bg-purple-100 dark:bg-purple-900/40 text-purple-600 dark:text-purple-300 group-hover:bg-purple-600 group-hover:text-white transition-colors">
              <Sparkles size={14} strokeWidth={2.25} />
            </span>
            {!iconified && (
              <span className="min-w-0 flex-1">
                <span className="block text-xs font-semibold text-content-primary leading-tight">
                  {t('nav.request_custom_module', {
                    defaultValue: 'Request a custom module',
                  })}
                </span>
                <span className="block text-2xs text-content-tertiary leading-tight mt-0.5 truncate">
                  {t('nav.request_custom_module_hint', {
                    defaultValue: 'Missing something? Tell us what you need',
                  })}
                </span>
              </span>
            )}
          </button>
        </div>
      </nav>

      {/* Admin / setup surfaces — rendered as a 2-column button grid
          (1-column in icon-only mode). Soft hairline separator + subtle
          paper-tint background as before. The grid keeps Users / Audit
          Log / Permissions / Modules / Settings / About visually grouped
          and out of the project-work nav flow above. */}
      <div
        className={clsx(
          'relative py-2 bg-black/[0.02] dark:bg-white/[0.02]',
          iconified ? 'px-2' : 'px-2',
        )}
      >
        <div
          className={clsx(
            'absolute top-0 h-px bg-gradient-to-r from-transparent via-border to-transparent',
            iconified ? 'left-2 right-2' : 'left-3 right-3',
          )}
        />
        <SidebarToolsCollapse iconified={iconified} forceOpen={editMode}>
        <AdminGrid
          items={adminGridWithEdit}
          activeRoute={activeRoute}
          iconified={iconified}
          onNavigate={onClose}
          editMode={editMode}
          hiddenSet={editingHidden}
          onToggleHidden={toggleItemHidden}
        />

        {customizeAtBottom && renderCustomize('bottom')}

        {/* Menu-editor action bar - pinned directly beneath the "Edit menu"
            tile so Save / Cancel stay in view the whole time the user is
            editing, instead of being buried at the end of the scrolling
            module list where they were easy to miss. Expanded sidebar only;
            iconified mode has no room and the editor needs the labels. */}
        {!iconified && editMode && (
          <div className="mt-2.5 flex items-center gap-1.5">
            <button
              type="button"
              onClick={saveEditMode}
              className="flex-1 flex items-center justify-center gap-1 rounded-lg border border-oe-blue/30 bg-oe-blue/10 px-2.5 py-2 text-xs font-medium text-oe-blue hover:bg-oe-blue/15 transition-colors"
            >
              <Check size={12} strokeWidth={2.25} />
              <span>{t('sidebar.save', { defaultValue: 'Save' })}</span>
            </button>
            <button
              type="button"
              onClick={cancelEditMode}
              className="flex-1 flex items-center justify-center gap-1 rounded-lg border border-border-light bg-surface-secondary/60 px-2.5 py-2 text-xs font-medium text-content-secondary hover:bg-surface-secondary hover:text-content-primary transition-colors"
            >
              <X size={12} strokeWidth={2.25} />
              <span>{t('sidebar.cancel', { defaultValue: 'Cancel' })}</span>
            </button>
            {visibleHiddenRoutes(editingHidden).length + editingHiddenGroups.length > 0 && (
              <span className="shrink-0 text-2xs text-content-tertiary tabular-nums">
                {t('sidebar.hidden_count', {
                  defaultValue: '{{count}} hidden',
                  count: visibleHiddenRoutes(editingHidden).length + editingHiddenGroups.length,
                })}
              </span>
            )}
          </div>
        )}

        {!iconified && editMode && <SidebarLayoutsPanel current={layoutSnapshot} onApply={applyLayout} />}

        {/* Update notification — compact clickable card in the sidebar; the
            whole card opens a full-screen modal with highlights + install
            commands when the user clicks it. In icon-only mode the card is
            too wide, so the same notice shows as one icon with a dot that
            opens About. `mt-3` breathes it away from the admin grid buttons
            above. */}
        {iconified ? (
          <UpdateBadge />
        ) : (
          <div className="mt-3">
            <UpdateNotification />
          </div>
        )}

        {/* Version + AGPL + GitHub link
            Layout: GitHub icon (left) · version · AGPL link.
            The GitHub link uses Lucide's Github mark — keeps the row aligned
            with the rest of the sidebar's lucide icons and gives a clear
            visual entry point to the source repo. */}
        {iconified ? (
          // Icon-only footer: GitHub + Telegram stacked. The expand
          // toggle lives on the floating edge-pill, not down here, so
          // users see only one toggle entry-point — no duplicate UI.
          (!footerPrefs.github || !footerPrefs.community) && (
          <div className="pt-2 pb-1 flex flex-col items-center gap-1">
            {!footerPrefs.github && (
              <a
                href="https://github.com/datadrivenconstruction/OpenConstructionERP"
                target="_blank"
                rel="noopener noreferrer"
                title={`${t('sidebar.github_repo', { defaultValue: 'GitHub repository' })} (v${APP_VERSION})`}
                aria-label={t('sidebar.github_repo', { defaultValue: 'GitHub repository' })}
                className="flex h-8 w-8 items-center justify-center rounded-md border border-border-light bg-surface-primary hover:bg-surface-elevated transition-all"
              >
                <Github size={14} strokeWidth={1.75} className="text-content-secondary" />
              </a>
            )}
            {!footerPrefs.community && (
              <a
                href="https://t.me/datadrivenconstruction"
                target="_blank"
                rel="noopener noreferrer"
                title={t('sidebar.community_title', { defaultValue: 'Community' })}
                aria-label={t('sidebar.telegram_community', { defaultValue: 'Telegram community' })}
                className="flex h-8 w-8 items-center justify-center rounded-md border border-border-light bg-surface-primary hover:bg-surface-elevated transition-all"
              >
                <svg viewBox="0 0 24 24" fill="currentColor" className="h-[13px] w-[13px] text-content-secondary" aria-hidden>
                  <path d="M9.78 18.65l.28-4.23 7.68-6.92c.34-.31-.07-.46-.52-.19L7.74 13.3 3.64 12c-.88-.25-.89-.86.2-1.3l15.97-6.16c.73-.33 1.43.18 1.15 1.3l-2.72 12.81c-.19.91-.74 1.13-1.5.71l-4.14-3.06-1.99 1.93c-.23.23-.42.42-.83.42z" />
                </svg>
              </a>
            )}
          </div>
          )
        ) : (
          // GitHub / Community / version row.
          //
          // The horizontal padding here MUST mirror AdminGrid's column geometry
          // (the parent `<div>` already gives us `px-2`; AdminGrid's `<ul>` uses
          // `grid-cols-2 gap-1` with no extra inner padding). Earlier this row
          // wrapped its buttons in another `px-2`, which made each button
          // ~8 px narrower than every admin tile above. The buttons are now
          // siblings of the admin grid in the layout coordinate space:
          // same outer `px-2`, same `gap-1` between the two cards.
          <div className="pb-2 pt-1 flex flex-col gap-1.5">
            {(!footerPrefs.github || !footerPrefs.community) && (
              <div className="grid grid-cols-2 gap-1">
                {!footerPrefs.github && (
                  <a
                    href="https://github.com/datadrivenconstruction/OpenConstructionERP"
                    target="_blank"
                    rel="noopener noreferrer"
                    title={t('sidebar.github_repo', { defaultValue: 'GitHub repository' })}
                    aria-label={t('sidebar.github_repo', { defaultValue: 'GitHub repository' })}
                    className={clsx(
                      'group flex h-8 w-full items-center justify-start gap-1.5 rounded-md border px-2 text-left transition-colors duration-fast ease-oe',
                      'focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
                      'border-border-light/60 bg-surface-primary text-content-secondary hover:bg-surface-secondary hover:text-content-primary hover:border-border-medium',
                    )}
                  >
                    <Github size={14} strokeWidth={1.75} aria-hidden className="shrink-0 text-content-secondary" />
                    <span className="min-w-0 flex-1 text-2xs font-medium leading-none whitespace-nowrap overflow-hidden text-ellipsis text-content-secondary">
                      GitHub
                    </span>
                  </a>
                )}
                {!footerPrefs.community && (
                  <a
                    href="https://t.me/datadrivenconstruction"
                    target="_blank"
                    rel="noopener noreferrer"
                    title={t('sidebar.join_telegram', { defaultValue: 'Join the Telegram community' })}
                    aria-label={t('sidebar.telegram_community', { defaultValue: 'Telegram community' })}
                    className={clsx(
                      'group flex h-8 w-full items-center justify-start gap-1.5 rounded-md border px-2 text-left transition-colors duration-fast ease-oe',
                      'focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
                      'border-border-light/60 bg-surface-primary text-content-secondary hover:bg-surface-secondary hover:text-content-primary hover:border-border-medium',
                    )}
                  >
                    <svg viewBox="0 0 24 24" fill="currentColor" className="h-[14px] w-[14px] shrink-0 text-content-secondary" aria-hidden>
                      <path d="M9.78 18.65l.28-4.23 7.68-6.92c.34-.31-.07-.46-.52-.19L7.74 13.3 3.64 12c-.88-.25-.89-.86.2-1.3l15.97-6.16c.73-.33 1.43.18 1.15 1.3l-2.72 12.81c-.19.91-.74 1.13-1.5.71l-4.14-3.06-1.99 1.93c-.23.23-.42.42-.83.42z" />
                    </svg>
                    <span className="min-w-0 flex-1 text-2xs font-medium leading-none whitespace-nowrap overflow-hidden text-ellipsis text-content-secondary">
                      {t('sidebar.community_title', { defaultValue: 'Community' })}
                    </span>
                  </a>
                )}
              </div>
            )}
            <div className="flex items-center justify-center gap-1.5 min-w-0">
              <span className="text-2xs text-content-tertiary">v{APP_VERSION}</span>
              <span className="text-2xs text-content-quaternary/40">·</span>
              <a
                href="/api/source"
                target="_blank"
                rel="noopener noreferrer"
                className="text-2xs text-content-tertiary hover:text-content-secondary transition-colors"
              >
                AGPL-3.0
              </a>
            </div>
          </div>
        )}
        </SidebarToolsCollapse>
      </div>
      {/* Mounted at the aside root so the dialog escapes any
          z-index / overflow trap imposed by the inner nav scroller.
          The dialog itself is full-screen modal (fixed inset-0) and
          self-renders only when open=true. */}
      <RequestCustomModuleDialog
        open={customModuleOpen}
        onClose={() => setCustomModuleOpen(false)}
      />
      {rowMenu && (
        <RowIconMenu
          x={rowMenu.x}
          y={rowMenu.y}
          route={rowMenu.route}
          isPinned={pinned.includes(rowMenu.route)}
          onTogglePin={() => {
            togglePin(rowMenu.route);
            setRowMenu(null);
          }}
          onHide={
            hiddenModules.includes(rowMenu.route)
              ? undefined
              : () => {
                  setHiddenModules([...hiddenModules, rowMenu.route]);
                  setRowMenu(null);
                }
          }
          hasOverride={Boolean(iconOverrides[rowMenu.route])}
          onCustomise={() => {
            setIconTarget({ route: rowMenu.route, label: rowMenu.label, icon: rowMenu.icon });
            setRowMenu(null);
          }}
          onReset={() => {
            setIconOverride(rowMenu.route, null);
            setRowMenu(null);
          }}
          onClose={() => setRowMenu(null)}
        />
      )}
      {iconTarget && (
        <Suspense fallback={null}>
          <MenuIconPicker
            route={iconTarget.route}
            label={iconTarget.label}
            defaultIcon={iconTarget.icon}
            onClose={() => setIconTarget(null)}
          />
        </Suspense>
      )}
      {!iconified && wideScreen && <SidebarResizeHandle rtl={isRTL} />}
    </aside>
  );
}

/** The right-click menu of a sidebar row: change or reset its icon. Opened
 *  by the context-menu key (Shift+F10) too; Shift+right-click keeps the
 *  browser's own menu. */
export function RowIconMenu({
  x,
  y,
  route,
  isPinned,
  onTogglePin,
  onHide,
  hasOverride,
  onCustomise,
  onReset,
  onClose,
}: {
  x: number;
  y: number;
  route: string;
  isPinned: boolean;
  onTogglePin: () => void;
  /** Absent when the row cannot be hidden (already hidden). */
  onHide?: () => void;
  hasOverride: boolean;
  onCustomise: () => void;
  onReset: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    ref.current?.querySelector<HTMLButtonElement>('button')?.focus();
    const onDown = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        const items = Array.from(ref.current?.querySelectorAll<HTMLButtonElement>('button') ?? []);
        const at = items.indexOf(document.activeElement as HTMLButtonElement);
        const next = e.key === 'ArrowDown' ? at + 1 : at - 1;
        items[(next + items.length) % items.length]?.focus();
        e.preventDefault();
      }
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    window.addEventListener('resize', onClose);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('resize', onClose);
    };
  }, [onClose]);

  const url = new URL(route, window.location.origin).toString();
  const addToast = useToastStore((st) => st.addToast);
  const openTab = () => {
    window.open(url, '_blank', 'noopener');
    onClose();
  };
  // A sized popup is a separate browser window, handy beside the main one on a second screen.
  const openWindow = () => {
    const w = Math.min(1440, window.screen.availWidth);
    const h = Math.min(960, window.screen.availHeight);
    window.open(url, '_blank', `noopener,popup,width=${w},height=${h}`);
    onClose();
  };
  const copyLink = () => {
    // Copy inside the click first: after an await the page may have lost focus and the clipboard keeps an old value.
    const report = (ok: boolean) =>
      addToast(
        ok
          ? { type: 'success', title: t('sidebar.row_link_copied', { defaultValue: 'Link copied' }), message: url }
          : { type: 'error', title: t('sidebar.row_link_copy_failed', { defaultValue: 'Could not copy the link' }), message: url },
      );
    if (copyTextNow(url)) report(true);
    else void copyToClipboard(url).then(report);
    onClose();
  };
  const left = Math.max(8, Math.min(x, window.innerWidth - 236));
  const top = Math.max(8, Math.min(y, window.innerHeight - 300));
  const itemClass =
    'flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-start text-sm text-content-primary hover:bg-surface-secondary focus-visible:bg-surface-secondary focus-visible:outline-none';
  return createPortal(
    <div
      ref={ref}
      role="menu"
      aria-label={t('sidebar.row_menu', { defaultValue: 'Menu item actions' })}
      className="fixed z-popover w-56 rounded-lg border border-border-light bg-surface-elevated p-1 shadow-lg animate-fade-in"
      style={{ left, top }}
    >
      <button type="button" role="menuitem" onClick={openTab} className={itemClass}>
        <ExternalLink size={14} aria-hidden className="shrink-0 text-content-tertiary" />
        {t('sidebar.row_open_tab', { defaultValue: 'Open in new tab' })}
      </button>
      <button type="button" role="menuitem" onClick={openWindow} className={itemClass}>
        <AppWindow size={14} aria-hidden className="shrink-0 text-content-tertiary" />
        {t('sidebar.row_open_window', { defaultValue: 'Open in new window' })}
      </button>
      <button type="button" role="menuitem" onClick={copyLink} className={itemClass}>
        <Link2 size={14} aria-hidden className="shrink-0 text-content-tertiary" />
        {t('sidebar.row_copy_link', { defaultValue: 'Copy link' })}
      </button>
      <div className="my-1 h-px bg-border-light" role="separator" />
      <button type="button" role="menuitem" onClick={onTogglePin} className={itemClass}>
        {isPinned ? (
          <PinOff size={14} aria-hidden className="shrink-0 text-content-tertiary" />
        ) : (
          <Pin size={14} aria-hidden className="shrink-0 text-content-tertiary" />
        )}
        {isPinned
          ? t('sidebar.row_unpin', { defaultValue: 'Unpin from top' })
          : t('sidebar.row_pin', { defaultValue: 'Pin to top' })}
      </button>
      {onHide && (
        <button type="button" role="menuitem" onClick={onHide} className={itemClass}>
          <EyeOff size={14} aria-hidden className="shrink-0 text-content-tertiary" />
          {t('sidebar.row_hide', { defaultValue: 'Hide from menu' })}
        </button>
      )}
      <div className="my-1 h-px bg-border-light" role="separator" />
      <button type="button" role="menuitem" onClick={onCustomise} className={itemClass}>
        <Palette size={14} aria-hidden className="shrink-0 text-content-tertiary" />
        {t('settings.menu_icons_customise', { defaultValue: 'Customise icon…' })}
      </button>
      {hasOverride && (
        <button type="button" role="menuitem" onClick={onReset} className={itemClass}>
          <RotateCcw size={14} aria-hidden className="shrink-0 text-content-tertiary" />
          {t('settings.menu_icons_reset_one', { defaultValue: 'Reset to default' })}
        </button>
      )}
    </div>,
    document.body,
  );
}

// The Learn card's frame and padding in the product colour: the section reads as its own product.
const BRAND_TINT = clsx(
  'rounded-xl p-1.5 border border-[color-mix(in_srgb,var(--oe-brand-design)_15%,transparent)]',
  'bg-gradient-to-br from-[color-mix(in_srgb,var(--oe-brand-design)_7%,transparent)] via-[color-mix(in_srgb,var(--oe-brand-design)_3%,transparent)] to-transparent',
  'dark:border-[color-mix(in_srgb,var(--oe-brand-design)_25%,transparent)] dark:from-[color-mix(in_srgb,var(--oe-brand-design)_14%,transparent)]',
);

/** The product's mark from the unmodified brand-kit SVGs, light or dark with the theme. */
function BrandMark({ brand }: { brand: 'design' }) {
  const src = (tone: 'light' | 'dark') => publicAsset(`/brand/${brand}/${brand}-mark-${tone}.svg`);
  return (
    <span className="relative inline-block h-4 w-4 shrink-0" aria-hidden>
      <img src={src('light')} alt="" draggable={false} className="block h-full w-full dark:hidden" />
      <img src={src('dark')} alt="" draggable={false} className="hidden h-full w-full dark:block" />
    </span>
  );
}

function NavGroupSection({
  label,
  description,
  isCollapsed,
  onToggle,
  children,
  iconified,
  editMode,
  isGroupHidden,
  onToggleGroupHidden,
  brand,
}: {
  label: string;
  description?: string;
  /** Product group: its brand mark replaces the dot and the section sits on a light tint of the brand colour. */
  brand?: 'design';
  isCollapsed: boolean;
  onToggle: () => void;
  children: React.ReactNode;
  iconified?: boolean;
  /** When true, the header shows an Eye / EyeOff control that hides or
   *  restores this whole section in one click, and the section renders
   *  dimmed while hidden — the section-level twin of the per-row toggle. */
  editMode?: boolean;
  isGroupHidden?: boolean;
  onToggleGroupHidden?: () => void;
}) {
  const { t } = useTranslation();
  const headers = useAppearanceStore((s) => s.menu.headers);
  // In icon-only mode there is no room for the group header chevron;
  // we surface group boundaries as a thin centred hairline and keep
  // the items always-expanded (per-group collapse is irrelevant when
  // labels aren't visible).
  if (iconified) {
    return (
      <div className="mb-1">
        <div className="my-1.5 mx-auto h-px w-6 bg-border-light" aria-hidden />
        {children}
      </div>
    );
  }
  // Header style "none": sections run on with a little air and no header, so
  // nothing can stay collapsed out of reach. The menu editor still needs the
  // section toggle, so edit mode falls back to the divider header.
  if (headers === 'none' && !editMode) {
    return <div className="oe-nav-group mt-2.5">{children}</div>;
  }
  if (headers === 'divider' || headers === 'none') {
    return (
      <div className={clsx('oe-nav-group mt-3 mb-0.5', brand && BRAND_TINT, editMode && isGroupHidden && 'opacity-50')}>
        <div className="mb-0.5 flex items-center gap-0.5">
          <button
            onClick={onToggle}
            aria-expanded={!isCollapsed}
            aria-label={
              isCollapsed
                ? t('common.expand_section', { defaultValue: 'Expand {{label}}', label })
                : t('common.collapse_section', { defaultValue: 'Collapse {{label}}', label })
            }
            className={clsx(
              'group flex min-w-0 flex-1 items-center gap-2 rounded-md px-2 py-1 text-start',
              'hover:bg-surface-secondary/60 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-oe-blue/40',
              'transition-colors duration-150',
            )}
          >
            {brand && <BrandMark brand={brand} />}
            {/* Sentence case as written: CSS uppercase maps the Turkish i wrongly. */}
            <span className="max-w-[75%] truncate text-2xs font-medium text-content-tertiary group-hover:text-content-secondary">
              {label}
            </span>
            <span className="h-px min-w-[1rem] flex-1 bg-border-light" aria-hidden />
            <ChevronDown
              size={12}
              strokeWidth={2}
              className={clsx(
                'shrink-0 text-content-quaternary transition-transform duration-200 group-hover:text-content-secondary',
                isCollapsed && '-rotate-90 rtl:rotate-90',
              )}
              aria-hidden
            />
          </button>
          {editMode && onToggleGroupHidden && (
            <button
              type="button"
              onClick={onToggleGroupHidden}
              aria-label={
                isGroupHidden
                  ? t('sidebar.show_group', { defaultValue: 'Show {{label}} section', label })
                  : t('sidebar.hide_group', { defaultValue: 'Hide {{label}} section', label })
              }
              className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-content-tertiary hover:bg-oe-blue/10 hover:text-oe-blue"
            >
              {isGroupHidden ? <EyeOff size={12} strokeWidth={2} /> : <Eye size={12} strokeWidth={2} />}
            </button>
          )}
        </div>
        {!isCollapsed && children}
      </div>
    );
  }
  // Expanded sidebar — render a clear section header with a subtle dot
  // glyph on the leading edge (modern-SaaS-style "rest" indicator) so the
  // grouping reads as a list, not a wall of indistinguishable rows.
  // Header is a real button so the entire row toggles the section, and
  // keyboard focus shows a clean ring without bleeding outside the
  // padded box.
  return (
    <div className={clsx('oe-nav-group mt-3 mb-0.5', brand && BRAND_TINT, editMode && isGroupHidden && 'opacity-50')}>
      {/* Header row — the collapse toggle plus, in Edit-menu mode, a
          section-level Eye / EyeOff control. Kept as sibling buttons (not
          nested) so both stay valid, focusable controls. */}
      <div className="mb-0.5 flex items-center gap-0.5">
      <button
        onClick={onToggle}
        aria-expanded={!isCollapsed}
        aria-label={
          isCollapsed
            ? t('common.expand_section', { defaultValue: 'Expand {{label}}', label })
            : t('common.collapse_section', { defaultValue: 'Collapse {{label}}', label })
        }
        className={clsx(
          'flex flex-1 min-w-0 items-center justify-between gap-2 rounded-md',
          'px-2 py-1 group cursor-pointer text-left',
          'hover:bg-surface-secondary/60 focus-visible:outline-none',
          'focus-visible:ring-1 focus-visible:ring-oe-blue/40',
          'transition-colors duration-150',
        )}
      >
        <span className="flex items-center gap-1.5 min-w-0">
          {/* Small leading dot — provides a calm visual rhythm down the
              sidebar so users can pick out group starts at a glance. */}
          {brand ? <BrandMark brand={brand} /> : <span
            className={clsx(
              'h-1 w-1 rounded-full shrink-0 transition-colors duration-150',
              isCollapsed
                ? 'bg-content-quaternary group-hover:bg-content-tertiary'
                : 'bg-oe-blue/55 group-hover:bg-oe-blue',
            )}
            aria-hidden
          />}
          <span className="text-2xs font-semibold uppercase tracking-wider text-content-tertiary group-hover:text-content-secondary transition-colors truncate">
            {label}
          </span>
        </span>
        <ChevronDown
          size={12}
          strokeWidth={2}
          className={clsx(
            'shrink-0 text-content-quaternary group-hover:text-content-secondary',
            'transition-transform duration-200 ease-[cubic-bezier(0.2,0.8,0.2,1)]',
            isCollapsed && '-rotate-90',
          )}
          aria-hidden
        />
      </button>
      {editMode && onToggleGroupHidden && (
        <button
          type="button"
          onClick={onToggleGroupHidden}
          aria-label={
            isGroupHidden
              ? t('sidebar.show_group', { defaultValue: 'Show {{label}} section', label })
              : t('sidebar.hide_group', { defaultValue: 'Hide {{label}} section', label })
          }
          title={
            isGroupHidden
              ? t('sidebar.show_group', { defaultValue: 'Show {{label}} section', label })
              : t('sidebar.hide_group', { defaultValue: 'Hide {{label}} section', label })
          }
          className={clsx(
            'flex h-6 w-6 shrink-0 items-center justify-center rounded-md',
            'text-content-tertiary hover:text-oe-blue hover:bg-oe-blue/10',
            'focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-oe-blue/40',
            'transition-colors duration-150',
          )}
        >
          {isGroupHidden ? (
            <EyeOff size={12} strokeWidth={2} />
          ) : (
            <Eye size={12} strokeWidth={2} />
          )}
        </button>
      )}
      </div>
      {!isCollapsed && description && (
        <p className="mb-1 px-2 text-2xs leading-snug text-content-quaternary">
          {description}
        </p>
      )}
      {!isCollapsed && children}
    </div>
  );
}

/** The Learn card: Videos and Cases, drawn above every other section.
 *
 *  It reads as a card rather than as one more group header, because it is not
 *  one more area of work; it is the way in for somebody still finding their
 *  feet, and the one section a user is invited to put away once they have.
 *  Hovering (or focusing) the header shows a hint that says so, and the hide
 *  control fades in beside the label. On a touch screen there is no hover, so
 *  the control is always visible there. In the menu editor the card behaves
 *  like every other section: dimmed while hidden, with the same eye toggle
 *  working on the editor's copy until Save. */
function LearnSection({
  label,
  iconified,
  editMode,
  isGroupHidden,
  onHide,
  onToggleGroupHidden,
  children,
}: {
  label: string;
  iconified: boolean;
  editMode: boolean;
  isGroupHidden: boolean;
  onHide: () => void;
  onToggleGroupHidden: () => void;
  children: React.ReactNode;
}) {
  const { t } = useTranslation();
  const hintId = 'sidebar-learn-hint';

  if (iconified) {
    return (
      <div
        data-testid="sidebar-learn"
        {...{ [LEARN_ANCHOR_ATTR]: 'sidebar' }}
        className={clsx(
          'mb-1 rounded-xl bg-oe-blue/[0.06] py-1 ring-1 ring-inset ring-oe-blue/10 dark:bg-oe-blue/[0.12]',
          editMode && isGroupHidden && 'opacity-50',
        )}
      >
        {children}
      </div>
    );
  }

  return (
    <section
      data-testid="sidebar-learn"
      aria-label={label}
      className={clsx(
        'relative mb-2 rounded-xl p-1.5',
        'border border-oe-blue/15 bg-gradient-to-br from-oe-blue/[0.07] via-oe-blue/[0.03] to-transparent',
        'dark:border-oe-blue/25 dark:from-oe-blue/[0.14] dark:via-oe-blue/[0.06]',
        editMode && isGroupHidden && 'opacity-50',
      )}
    >
      <div className="group/learnhead relative flex items-center gap-1.5 px-1.5 pb-1 pt-0.5">
        <span
          {...{ [LEARN_ANCHOR_ATTR]: 'sidebar' }}
          className="flex h-5 w-5 shrink-0 items-center justify-center"
          aria-hidden
        >
          <AcademyMark className="h-4 w-4" />
        </span>
        <span
          className="min-w-0 flex-1 truncate text-2xs font-semibold uppercase tracking-wider text-oe-blue/80 dark:text-oe-blue"
        >
          {label}
        </span>
        {editMode ? (
          <button
            type="button"
            onClick={onToggleGroupHidden}
            aria-label={
              isGroupHidden
                ? t('sidebar.show_group', { defaultValue: 'Show {{label}} section', label })
                : t('sidebar.hide_group', { defaultValue: 'Hide {{label}} section', label })
            }
            title={
              isGroupHidden
                ? t('sidebar.show_group', { defaultValue: 'Show {{label}} section', label })
                : t('sidebar.hide_group', { defaultValue: 'Hide {{label}} section', label })
            }
            className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-content-tertiary transition-colors hover:bg-oe-blue/10 hover:text-oe-blue focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-oe-blue/40"
          >
            {isGroupHidden ? <EyeOff size={12} strokeWidth={2} /> : <Eye size={12} strokeWidth={2} />}
          </button>
        ) : (
          <>
            <button
              type="button"
              data-testid="sidebar-learn-hide"
              onClick={onHide}
              aria-label={t('sidebar.learn.hide', { defaultValue: 'Hide video guides & use cases' })}
              aria-describedby={hintId}
              className={clsx(
                'flex h-6 shrink-0 items-center gap-1 rounded-md px-1.5 text-2xs font-medium text-content-tertiary',
                'hover:bg-oe-blue/10 hover:text-oe-blue',
                'focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-oe-blue/40',
                // Fades in with the header's hover or keyboard focus; always
                // shown where the device cannot hover.
                'opacity-0 transition-opacity duration-150',
                'group-hover/learnhead:opacity-100 group-focus-within/learnhead:opacity-100',
                '[@media(hover:none)]:opacity-100',
              )}
            >
              <EyeOff size={12} strokeWidth={2} aria-hidden />
              <span>{t('sidebar.learn.hide_short', { defaultValue: 'Hide' })}</span>
            </button>
            {/* The hint sits inside the card's width, so the nav's own
                overflow cannot clip it; it overlays the rows below rather
                than pushing them down. */}
            <div
              id={hintId}
              role="tooltip"
              className={clsx(
                'pointer-events-none absolute inset-x-0 top-full z-20 mt-1',
                'rounded-lg bg-slate-900 px-2.5 py-2 text-2xs leading-snug text-white shadow-lg',
                'ring-1 ring-black/5 dark:ring-white/10',
                'invisible translate-y-1 opacity-0 transition-all duration-150',
                'group-hover/learnhead:visible group-hover/learnhead:translate-y-0 group-hover/learnhead:opacity-100 group-hover/learnhead:delay-300',
                'group-focus-within/learnhead:visible group-focus-within/learnhead:translate-y-0 group-focus-within/learnhead:opacity-100',
              )}
            >
              {t('sidebar.learn.hint_topbar', {
                defaultValue:
                  'Tutorial videos and guided cases to learn the platform. Hide this section and it folds into the graduation cap in the top bar; one click there brings it back.',
              })}
            </div>
          </>
        )}
      </div>
      {children}
    </section>
  );
}

function SidebarItem({
  item,
  label,
  onClick,
  badge: numericBadge,
  seq,
  isPinned,
  onTogglePin,
  activeRoute,
  iconified,
  compact,
  editMode,
  isItemHidden,
  onToggleHidden,
  onRowMenu,
  description,
}: {
  item: NavItem;
  label: string;
  /** One line under the label (Menu Studio density "With descriptions"). */
  description?: string;
  onClick?: () => void;
  badge?: number;
  seq?: number | null;
  isPinned?: boolean;
  onTogglePin?: (route: string) => void;
  activeRoute?: string | null;
  iconified?: boolean;
  compact?: boolean;
  /** When true, the row is in menu-editor mode and shows an Eye / EyeOff
   *  toggle instead of the pin button. Hidden rows render dimmed so the
   *  user can see at a glance what will be filtered out on Save. */
  editMode?: boolean;
  isItemHidden?: boolean;
  onToggleHidden?: (route: string) => void;
  /** Right-click (or the context-menu key): offer to change this row's icon. */
  onRowMenu?: (target: IconTarget, x: number, y: number) => void;
}) {
  const { t } = useTranslation();
  const labelMode = useSidebarPrefsStore((s) => s.labelMode);
  const Icon = useMenuIcon(item.to, item.icon);
  const tone = sectionTone(item.to);
  const handleContextMenu = (e: React.MouseEvent<HTMLElement>) => {
    if (!onRowMenu || e.shiftKey) return;
    e.preventDefault();
    // The context-menu key fires with no pointer position: anchor to the row.
    const r = e.currentTarget.getBoundingClientRect();
    const keyboard = e.clientX === 0 && e.clientY === 0;
    const target = { route: item.to, label, icon: item.icon };
    onRowMenu(target, keyboard ? r.left + 24 : e.clientX, keyboard ? r.bottom : e.clientY);
  };
  const chordChoices = gChordPref.use();
  const chord = chordForRoute(item.to);
  const kbdHint = chord ? `G ${chordKey(chord, chordChoices).toUpperCase()}` : undefined;
  const tourTestId = PRODUCT_TOUR_NAV_TESTIDS[item.to];
  // Hover tooltip: label, plus the "when to use this" one-liner when the
  // item defines one (procurement look-alikes, #280). Kept on one line.
  const helpText = item.helpKey
    ? t(item.helpKey, { defaultValue: item.defaultHelp ?? '' })
    : '';
  const titleText = helpText ? `${label} - ${helpText}` : label;

  // Route-transition feedback: while THIS row's destination is loading
  // (history pushed, React location not yet committed — see
  // navigationProgress.ts) swap the icon for a spinner. Boolean selector
  // so only the affected row re-renders. Items that pin a query string
  // ("/boq?tab=…") must match it exactly; plain items match pathname.
  const itemPath = item.to.split('?')[0];
  const isPendingTarget = useNavPendingStore((s) => {
    if (!s.pendingPath) return false;
    return item.to.includes('?')
      ? s.pendingPath === item.to
      : s.pendingPath.split('?')[0] === itemPath;
  });

  const handlePinClick = (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    onTogglePin?.(item.to);
  };

  const handleHiddenClick = (e: React.MouseEvent) => {
    // Eye-toggle inside the row must NEVER navigate — the row is still
    // a NavLink so a bubbled click would otherwise route the user away
    // from wherever they're currently editing the menu.
    e.preventDefault();
    e.stopPropagation();
    onToggleHidden?.(item.to);
  };

  // Single source of truth for active state — Sidebar picks one winning
  // route across all visible items, so only the most-specific match
  // lights up (no more "/bim" + "/bim/rules" both glowing blue).
  const isActive = activeRoute === item.to;
  const hasQuery = item.to.includes('?');

  // Icon-only branch — short-circuits the full row layout. Native
  // `title` surfaces the label on hover; the active-state dot replaces
  // the 2px accent bar (which would clip the centred icon at 48px wide).
  if (iconified) {
    const hasBadge =
      (numericBadge != null && numericBadge > 0) || Boolean(item.badge);
    return (
      <NavLink
        to={item.to}
        end={item.to === '/' || hasQuery}
        onClick={onClick}
        title={titleText}
        aria-label={label}
        onContextMenu={handleContextMenu}
        data-active={isActive || undefined}
        onMouseEnter={() => preloadRouteOnHover(item.to)}
        onMouseLeave={() => cancelRoutePreload(item.to)}
        {...(item.tourId ? { 'data-tour': item.tourId } : {})}
        {...(tourTestId ? { 'data-testid': tourTestId } : {})}
        className={() =>
          clsx(
            'oe-nav-rail-row relative mx-auto flex h-9 w-9 items-center justify-center rounded-md transition-colors duration-fast ease-oe',
            isActive
              ? 'bg-oe-blue/[0.14] text-oe-blue shadow-[inset_0_0_0_1px_rgba(0,122,255,0.18)] dark:bg-oe-blue/25'
              : 'text-content-secondary hover:bg-surface-secondary hover:text-content-primary',
            editMode && isItemHidden && 'opacity-50',
          )
        }
      >
        <span className="oe-nav-icon" data-tone={tone}>
          {isPendingTarget ? (
            <Loader2 size={16} className="oe-nav-spinner text-oe-blue" />
          ) : (
            <Icon size={16} strokeWidth={isActive ? 2 : 1.75} />
          )}
        </span>
        {hasBadge && (
          <span
            className={clsx(
              'absolute top-1 right-1 h-1.5 w-1.5 rounded-full',
              isActive ? 'bg-oe-blue' : 'bg-semantic-error/80',
            )}
            aria-hidden
          />
        )}
      </NavLink>
    );
  }

  return (
      <NavLink
        to={item.to}
        end={item.to === '/' || hasQuery}
        onMouseEnter={() => preloadRouteOnHover(item.to)}
        onMouseLeave={() => cancelRoutePreload(item.to)}
        onClick={(e) => {
          // In edit mode the row is a "hide/show this item" target —
          // navigating away while the user is curating the menu would
          // be jarring and lose the unsaved working set. We swallow
          // navigation here and let the trailing eye-toggle handle
          // the actual state change instead.
          if (editMode) {
            e.preventDefault();
            onToggleHidden?.(item.to);
            return;
          }
          onClick?.();
        }}
        title={titleText}
        onContextMenu={handleContextMenu}
        data-active={isActive || undefined}
        {...(item.tourId ? { 'data-tour': item.tourId } : {})}
        {...(tourTestId ? { 'data-testid': tourTestId } : {})}
        className={() => {
          const active = isActive;
          return clsx(
            'oe-nav-row',
            // 2px transparent left border on every item — when active
            // it flips to oe-blue. No layout shift between states. The
            // accent bar is the entire visual change for "active",
            // alongside the subtle background tint and bolded label.
            // This is the modern-SaaS pattern — solid, calm, fast.
            'relative flex items-center rounded-md border-l-2 border-transparent',
            'transition-colors duration-fast ease-oe',
            compact
              ? 'gap-1.5 pl-2 pr-1.5 py-[3px] text-xs'
              : 'gap-1.5 pl-2 pr-2 py-1 text-sm',
            item.highlight && !active
              ? 'font-medium bg-gradient-to-r from-[#7c3aed]/10 to-[#0ea5e9]/10 text-[#6d28d9] hover:from-[#7c3aed]/15 hover:to-[#0ea5e9]/15'
              : active
                ? 'font-semibold border-oe-blue bg-oe-blue/[0.14] text-oe-blue shadow-[inset_0_0_0_1px_rgba(0,122,255,0.06)] dark:bg-oe-blue/25'
                : 'font-medium text-content-secondary hover:bg-surface-secondary hover:text-content-primary',
            editMode && isItemHidden && 'opacity-50',
          );
        }}
      >
        {/* Project-focus sequence number — only set for rows the active
            project needs (focus mode on). A small leading chip so the
            menu reads as a numbered route while keeping its order. */}
        {seq != null && (
          <span
            className={clsx(
              'shrink-0 flex h-3.5 min-w-[14px] items-center justify-center rounded-full px-1 text-2xs font-semibold tabular-nums opacity-60 transition-colors',
              isActive
                ? 'bg-oe-blue/20 text-oe-blue'
                : 'bg-content-tertiary/15 text-content-tertiary',
            )}
            aria-hidden
          >
            {seq}
          </span>
        )}
        <span className="oe-nav-icon" data-tone={tone}>
          {isPendingTarget ? (
            <Loader2
              size={compact ? 14 : 16}
              className="oe-nav-spinner shrink-0 text-oe-blue"
            />
          ) : (
            <Icon size={compact ? 14 : 16} strokeWidth={isActive ? 2 : 1.75} className="shrink-0" />
          )}
        </span>
        {/* German compound words (Leistungsverzeichnisse, Element-Abnahme)
            overflow a single 264px line, so labels may wrap onto a second
            line instead of clipping mid-word. The title tooltip stays as
            the safety net for labels that exceed even two lines. */}
        {description ? (
          <span className="flex min-w-0 flex-col">
            <span
              className={clsx('min-w-0 leading-snug', labelMode === 'single' ? 'truncate whitespace-nowrap' : 'break-words')}
              title={label}
            >
              {label}
            </span>
            <span className="truncate text-2xs font-normal leading-tight text-content-tertiary">{description}</span>
          </span>
        ) : (
          <span
            className={clsx('min-w-0 leading-snug', labelMode === 'single' ? 'truncate whitespace-nowrap' : 'break-words')}
            title={label}
          >
            {label}
          </span>
        )}
        {/* Right-edge cluster — kbd hint first, badges last, so the
            BETA / NEW chips always sit at the absolute right margin
            (flush against the row edge) instead of being pushed inward
            by the fixed-width keyboard hint column. Reserve the 26px
            kbd column ONLY when this row actually has a shortcut —
            empty rows previously paid the same 26px tax for nothing,
            squeezing the label width and triggering avoidable
            ellipsis truncation. */}
        <span className={clsx('oe-nav-trail ms-auto flex items-center shrink-0', compact ? 'gap-1 ps-1' : 'gap-1.5 ps-1.5')}>
          {!compact && (
            <span
              className={clsx(
                'hidden lg:inline-flex justify-end items-center gap-0.5 text-2xs font-medium tracking-wide tabular-nums',
                kbdHint ? 'min-w-[26px]' : 'min-w-0',
                isActive ? 'text-oe-blue/60' : 'text-content-quaternary',
              )}
            >
              {kbdHint ?? (
                <ChevronRight
                  size={12}
                  className="oe-hover-arrow text-content-tertiary"
                />
              )}
            </span>
          )}
          {numericBadge != null && numericBadge > 0 && (
            <span
              className={clsx(
                'flex h-4 min-w-[1.25rem] items-center justify-center rounded-full text-2xs font-semibold px-1 transition-colors',
                isActive
                  ? 'bg-oe-blue text-white'
                  : 'bg-surface-tertiary text-content-secondary',
              )}
            >
              {numericBadge > 99 ? '99+' : numericBadge}
            </span>
          )}
          <NavItemBadge itemId={item.to} />
          {item.badge && (
            <span
              className={clsx(
                item.badge === 'BETA'
                  ? 'text-2xs font-medium uppercase tracking-wide px-1.5 py-px rounded text-content-quaternary bg-surface-tertiary/60 dark:bg-surface-tertiary/40'
                  : item.highlight
                    ? 'text-2xs font-semibold px-1.5 py-0.5 rounded-full bg-gradient-to-r from-[#7c3aed] to-[#0ea5e9] text-white'
                    : 'text-2xs font-semibold px-1.5 py-0.5 rounded-full text-content-tertiary',
              )}
            >
              {item.badge === 'BETA' ? 'beta' : item.badge}
            </span>
          )}
        </span>
        {/* Edit-mode wins over pin — when the user is curating the menu,
            the trailing slot becomes a persistent Eye/EyeOff toggle so
            they can hide/show every item in one click. Normal mode
            falls back to the pin button. */}
        {editMode && onToggleHidden ? (
          <button
            type="button"
            onClick={handleHiddenClick}
            data-pinned="true"
            aria-label={
              isItemHidden
                ? t('sidebar.show_item', { defaultValue: 'Show {{label}}', label })
                : t('sidebar.hide_item', { defaultValue: 'Hide {{label}}', label })
            }
            title={
              isItemHidden
                ? t('sidebar.show_item', { defaultValue: 'Show {{label}}', label })
                : t('sidebar.hide_item', { defaultValue: 'Hide {{label}}', label })
            }
            className={clsx(
              'oe-pin-btn ms-1 flex h-4 w-4 shrink-0 items-center justify-center rounded',
              'text-content-quaternary hover:text-oe-blue hover:bg-oe-blue/10',
              isItemHidden && 'text-content-quaternary/70',
            )}
          >
            {isItemHidden ? (
              <EyeOff size={10} strokeWidth={2} />
            ) : (
              <Eye size={10} strokeWidth={2} />
            )}
          </button>
        ) : (
          /* Pin / unpin button — only shown when the item supports it
             (any item with an onTogglePin handler). Visible on hover or
             persistently when pinned. Click does not navigate. */
          onTogglePin && (
            <button
              type="button"
              onClick={handlePinClick}
              data-pinned={isPinned ? 'true' : undefined}
              aria-label={
                isPinned
                  ? t('nav.unpin', { defaultValue: 'Unpin {{label}}', label })
                  : t('nav.pin', { defaultValue: 'Pin {{label}}', label })
              }
              title={
                isPinned
                  ? t('nav.unpin', { defaultValue: 'Unpin {{label}}', label })
                  : t('nav.pin', { defaultValue: 'Pin {{label}}', label })
              }
              className={clsx(
                'oe-pin-btn ms-1 flex h-4 w-4 shrink-0 items-center justify-center rounded',
                'text-content-quaternary hover:text-oe-blue hover:bg-oe-blue/10',
                isPinned && 'text-oe-blue',
              )}
            >
              {isPinned ? <PinOff size={10} strokeWidth={2} /> : <Pin size={10} strokeWidth={2} />}
            </button>
          )
        )}
      </NavLink>
  );
}

/** 2-column button grid for admin/setup surfaces (Users, Audit Log,
 *  Permissions Matrix, Modules, Settings, About). Renders pinned at the
 *  bottom of the sidebar above the GitHub/version footer.
 *
 *  Layout:
 *    - Expanded sidebar  → grid-cols-2, square-ish tiles with icon
 *                          stacked above the label.
 *    - Iconified sidebar → single column, icon-only tiles (same width
 *                          as the rest of the iconified rail).
 *
 *  Active route uses the same translucent oe-blue highlight as the
 *  iconified branch of `SidebarItem`, so the visual language is
 *  consistent across the whole sidebar. */
function AdminGrid({
  items,
  activeRoute,
  iconified,
  onNavigate,
  editMode,
  hiddenSet,
  onToggleHidden,
}: {
  /** Admin-grid tiles. Most are plain routes (`to`); a tile may instead
   *  carry an `onClick` to run an in-place action (e.g. the "Edit menu"
   *  tile that opens the sidebar customiser) rather than navigate. */
  items: AdminGridItem[];
  activeRoute?: string | null;
  iconified?: boolean;
  onNavigate?: () => void;
  /** When true, each tile becomes a hide/show target: clicking it toggles
   *  the tile's hidden state instead of navigating, it dims while hidden,
   *  and an Eye / EyeOff indicator shows its state. Mirrors the per-row
   *  editor on the nav list so the whole menu curates in one gesture. */
  editMode?: boolean;
  hiddenSet?: string[];
  onToggleHidden?: (route: string) => void;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();

  // Every tile hidden: render nothing instead of an empty list.
  if (items.length === 0) return null;

  if (iconified) {
    // Icon-only rail — stack as a single column, matching the rest of
    // the iconified sidebar (each tile is 36×36 like SidebarItem).
    return (
      <ul className="flex flex-col items-center gap-1">
        {items.map((item) => {
          const Icon = item.icon;
          const isActive = activeRoute === item.to;
          const label = (item.label ?? t(item.labelKey, { defaultValue: item.defaultLabel }));
          const tileClass = clsx(
            'relative flex h-9 w-9 items-center justify-center rounded-md transition-colors duration-fast ease-oe',
            isActive
              ? 'bg-oe-blue/[0.14] text-oe-blue shadow-[inset_0_0_0_1px_rgba(0,122,255,0.18)] dark:bg-oe-blue/25'
              : 'text-content-secondary hover:bg-surface-secondary hover:text-content-primary',
          );
          // Action tiles (e.g. "Edit menu") run in place — render a button so
          // they never navigate and don't close the drawer.
          if (item.onClick) {
            return (
              <li key={item.to}>
                <button
                  type="button"
                  onClick={item.onClick}
                  title={label}
                  aria-label={label}
                  className={tileClass}
                >
                  <Icon size={16} strokeWidth={1.75} aria-hidden />
                </button>
              </li>
            );
          }
          return (
            <li key={item.to}>
              <NavLink
                to={item.to}
                onClick={onNavigate}
                title={label}
                aria-label={label}
                className={() => tileClass}
              >
                <Icon size={16} strokeWidth={isActive ? 2 : 1.75} aria-hidden />
              </NavLink>
            </li>
          );
        })}
      </ul>
    );
  }

  // Expanded mode: 2×N grid. Each tile is a real <button> so keyboard
  // focus + Enter activation Just Work; we navigate imperatively so the
  // button retains semantics (NavLink renders as <a>, which would
  // confuse screen readers that expect a button grid). In edit mode the
  // tile stops navigating and instead toggles its own hidden state, dims
  // while hidden and shows an Eye / EyeOff indicator — the bottom-cluster
  // twin of the per-row editor above.
  return (
    <ul className="grid grid-cols-2 gap-1">
      {items.map((item) => {
        const Icon = item.icon;
        const isActive = activeRoute === item.to;
        const label = (item.label ?? t(item.labelKey, { defaultValue: item.defaultLabel }));
        const editable = editMode && !!onToggleHidden;
        const isHidden = editable ? (hiddenSet?.includes(item.to) ?? false) : false;
        const editLabel = isHidden
          ? t('sidebar.show_item', { defaultValue: 'Show {{label}}', label })
          : t('sidebar.hide_item', { defaultValue: 'Hide {{label}}', label });
        return (
          <li key={item.to}>
            <button
              type="button"
              onClick={() => {
                if (editable) {
                  onToggleHidden!(item.to);
                  return;
                }
                // Action tile (e.g. "Edit menu") runs in place; keep the
                // drawer open so the customiser it toggles stays visible.
                if (item.onClick) {
                  item.onClick();
                  return;
                }
                navigate(item.to);
                onNavigate?.();
              }}
              aria-label={editable ? editLabel : label}
              aria-current={!editMode && isActive ? 'page' : undefined}
              aria-pressed={editable ? isHidden : undefined}
              title={editable ? editLabel : label}
              className={clsx(
                'group flex h-8 w-full items-center justify-start gap-1.5 rounded-md border px-2 text-left transition-colors duration-fast ease-oe',
                'focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
                isActive && !editMode
                  ? 'border-transparent bg-oe-blue/[0.14] text-oe-blue shadow-[inset_0_0_0_1px_rgba(0,122,255,0.18)] dark:bg-oe-blue/25'
                  : 'border-border-light/60 bg-surface-primary text-content-secondary hover:bg-surface-secondary hover:text-content-primary hover:border-border-medium dark:border-border-light/40 dark:bg-transparent dark:hover:bg-surface-secondary/60',
                isHidden && 'opacity-50',
              )}
            >
              <Icon
                size={14}
                strokeWidth={isActive && !editMode ? 2 : 1.75}
                aria-hidden
                className="shrink-0"
              />
              <span className="min-w-0 flex-1 text-2xs font-medium leading-none whitespace-nowrap overflow-hidden text-ellipsis">
                {label}
              </span>
              {editable && (
                <span aria-hidden className="shrink-0 text-content-quaternary">
                  {isHidden ? <EyeOff size={12} strokeWidth={2} /> : <Eye size={12} strokeWidth={2} />}
                </span>
              )}
            </button>
          </li>
        );
      })}
    </ul>
  );
}

const RECENT_TYPE_ICONS: Record<string, LucideIcon> = {
  project: FolderOpen,
  boq: Table2,
  schedule: CalendarDays,
  task: ClipboardList,
  rfi: HelpCircle,
  contact: Users,
};

/** Floating Recent button — rendered by AppLayout in the bottom-right corner. */
export function FloatingRecentButton() {
  const { t } = useTranslation();
  const recentItems = useRecentStore((s) => s.items);
  const [open, setOpen] = useState(false);
  const hiddenByChoice = floatingPref.use().recent;

  if (recentItems.length === 0 || hiddenByChoice) return null;
  const displayed = recentItems.slice(0, 5);

  return (
    // Smaller, slightly higher than the Chat FAB so they stack visually
    <div className="oe-dock-aware fixed bottom-24 end-4 z-40">
      {/* Popover */}
      {open && (
        <div className="absolute bottom-12 end-0 w-72 rounded-xl border border-border-light bg-surface-primary shadow-xl overflow-hidden">
          <div className="flex items-center justify-between px-4 py-2.5 border-b border-border-light">
            <span className="text-xs font-semibold text-content-primary">{t('nav.recent', { defaultValue: 'Recent' })}</span>
            <button
              onClick={() => setOpen(false)}
              aria-label={t('common.close', { defaultValue: 'Close' })}
              title={t('common.close', { defaultValue: 'Close' })}
              className="p-0.5 rounded text-content-tertiary hover:text-content-primary"
            >
              <X size={14} aria-hidden="true" />
            </button>
          </div>
          <ul className="py-1.5 max-h-60 overflow-y-auto">
            {displayed.map((item) => {
              const Icon = RECENT_TYPE_ICONS[item.type] || FolderOpen;
              return (
                <li key={item.id}>
                  <NavLink
                    to={item.url}
                    onClick={() => setOpen(false)}
                    title={item.title}
                    className="flex items-center gap-2 px-4 py-2 text-sm font-medium text-content-secondary hover:bg-surface-secondary hover:text-content-primary transition-all"
                  >
                    <Icon size={14} strokeWidth={1.75} className="shrink-0 text-content-tertiary" />
                    <span className="truncate flex-1">{item.title}</span>
                    <span className="text-2xs text-content-quaternary shrink-0 tabular-nums">
                      {new Date(item.visitedAt).toLocaleTimeString(getIntlLocale(), { hour: '2-digit', minute: '2-digit' })}
                    </span>
                  </NavLink>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {/* FAB button */}
      <button
        onClick={() => setOpen((p) => !p)}
        aria-label={t('nav.recent', { defaultValue: 'Recent' })}
        aria-haspopup="dialog"
        aria-expanded={open}
        className={clsx(
          'w-10 h-10 rounded-full flex items-center justify-center shadow-lg border transition-all duration-200 hover:scale-105 active:scale-95',
          open
            ? 'bg-oe-blue text-white border-oe-blue shadow-oe-blue/20'
            : 'bg-surface-primary text-content-secondary border-border-light hover:border-oe-blue/30 hover:text-oe-blue',
        )}
        title={t('nav.recent', { defaultValue: 'Recent' })}
      >
        <History size={20} strokeWidth={2} aria-hidden="true" />
      </button>
    </div>
  );
}

