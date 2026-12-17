// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { apiGet, apiPost, apiPatch, apiDelete } from '@/shared/lib/api';
import { fetchProjectList, fetchProjectListByStatus } from '@/shared/lib/projectList';

export interface ProjectAddress {
  street?: string | null;
  city?: string | null;
  state?: string | null;
  country?: string | null;
  postal_code?: string | null;
  /** Resolved coordinates are cached here after the first geocode so
   *  the client doesn't re-hit Nominatim on every project open. */
  lat?: number | null;
  lng?: number | null;
  /** OC-11: precision of the geocoded location (city/street/address). */
  location_precision?: 'city' | 'street' | 'address' | 'region' | 'country' | null;
  /** Where lat/lng came from: 'suggestion' (picked), 'pin' / 'user_pick' (decided), 'geocoder' (server), 'client_geocode'. */
  coord_source?: string | null;
  coord_at?: string | null;
  /** The point that lost a reconciliation by more than a few km; offered to the user as an alternative. */
  coord_conflict?: { lat: number; lng: number; source: string; distance_km: number } | null;
}

/** RFC 37 §3 — single FX rate row attached to a project.
 *  Rate stored as a Decimal-precise string (SQLite parity). */
export interface ProjectFxRate {
  code: string;
  rate: string;
  label?: string | null;
}

export interface Project {
  id: string;
  /** The company the project belongs to; null means the default company. */
  legal_entity_id?: string | null;
  legal_entity_branch_id?: string | null;
  /** A contact-list company named as the project's company instead of an own one. */
  company_contact_id?: string | null;
  name: string;
  description: string;
  region: string;
  classification_standard: string;
  currency: string;
  locale: string;
  validation_rule_sets: string[];
  /** Item #27 — compliance rule packs enforced at workflow gates. */
  compliance_rule_packs?: string[];
  status: string;
  phase?: string | null;
  owner_id: string;
  address?: ProjectAddress | null;
  /** ISO 3166-1 alpha-2 country code (drives the AIA G702/G703 gate). */
  country_code?: string | null;
  /** ISO 3166-2 state or province (e.g. US-CA). Rules set below the country,
   *  such as a cap on a home-improvement deposit, read it. */
  subdivision_code?: string | null;
  /** Component-level input tax on assemblies (off by default). */
  component_tax_enabled?: boolean;
  /** Default for a component that does not say: recoverable or cost_incorporated. */
  component_tax_treatment?: 'recoverable' | 'cost_incorporated';
  /** Whether the client is a public buyer; null when not recorded. */
  works?: ProjectWorks | null;
  /** Team-wide project colour "#rrggbb"; null derives one from the id. */
  color?: string | null;
  /** Link to the project folder outside the platform; null when not set. */
  external_folder_url?: string | null;
  /**
   * True when this project may use AIA G702/G703 payment applications
   * (US/CA/AU only). Computed server-side from the project country; the
   * front end keys the AIA UI off this so it never renders elsewhere.
   */
  is_aia_eligible?: boolean;
  /**
   * True when the project's country has a standard payment certificate
   * (hakediş) layout. Computed server-side; a contract may still configure a
   * layout of its own in any country.
   */
  is_hakedis_eligible?: boolean;
  metadata: Record<string, unknown>;
  /** Building type, e.g. "office" / "hospital" - maps to a benchmark cell. */
  project_type?: string | null;
  /** Gross floor area in m2 GFA as a decimal-string. Used by Cost Benchmarks. */
  gross_floor_area?: string | null;
  /** RFC 37 #88 — additional currencies + FX rate to project.currency. */
  fx_rates?: ProjectFxRate[];
  /** RFC 37 #89 — per-project VAT override (percentage string, e.g. "21"). */
  default_vat_rate?: string | null;
  /** RFC 37 #93 — project-scoped custom units (synced across browsers). */
  custom_units?: string[];
  /** Optional budget target / estimate ceiling (decimal-string). */
  budget_estimate?: string | null;
  created_at: string;
  updated_at: string;
}

/**
 * Whether a project's client is a public buyer. Where a country's retention
 * law follows the client (France), new contracts start from that law's terms.
 */
export type ProjectWorks = 'public' | 'private';

export interface CreateProjectData {
  /** The ONLY hard-required field on the backend `ProjectCreate` schema. */
  name: string;
  description?: string;
  region?: string;
  classification_standard?: string;
  currency?: string;
  locale?: string;
  regional_factor?: number;
  /** Optional postal address — used to anchor the project map + weather. */
  address?: ProjectAddress | null;
  /** ISO 3166-1 alpha-2 country code resolved from address or manual input. */
  country_code?: string | null;
  /** ISO 3166-2 state or province, e.g. US-CA; null clears it. */
  subdivision_code?: string | null;
  component_tax_enabled?: boolean;
  component_tax_treatment?: 'recoverable' | 'cost_incorporated';
  /** Public buyer or private client; omitted or null when not recorded. */
  works?: ProjectWorks | null;
  /** http(s), file, smb or UNC link to the project folder; null clears it. */
  external_folder_url?: string | null;
  /** Phase-12 expansion fields — all optional on the backend schema. */
  project_code?: string | null;
  project_type?: string | null;
  client_id?: string | null;
  contract_value?: string | null;
  budget_estimate?: string | null;
  planned_start_date?: string | null;
  planned_end_date?: string | null;
  /** Omitted or null: the server stores the country's default. */
  unit_system?: 'metric' | 'imperial' | null;
}

/** Patch payload — every field is optional; only included keys are updated. */
export interface UpdateProjectData extends Partial<CreateProjectData> {
  fx_rates?: ProjectFxRate[];
  default_vat_rate?: string | null;
  custom_units?: string[];
  /** Merged into the stored metadata; ``unit_system`` is 'metric' or 'imperial'. */
  metadata?: Record<string, unknown>;
  /** Free-form lifecycle status (<=50 chars), e.g. active/waiting/on_hold/finished. */
  status?: string;
}

/* ── Unified Project Dashboard types ─────────────────────────────────── */

export interface DashboardBudget {
  original: string;
  revised: string;
  committed: string;
  actual: string;
  forecast: string;
  consumed_pct: string;
  warning_level: 'normal' | 'warning' | 'critical';
}

export interface DashboardSchedule {
  total_activities: number;
  completed: number;
  in_progress: number;
  delayed: number;
  progress_pct: string;
  critical_activities: number;
  next_milestone: { name: string; date: string } | null;
}

export interface DashboardQuality {
  open_defects: number;
  open_observations: number;
  high_risk_observations: number;
  pending_inspections: number;
  ncrs_open: number;
  validation_score: string;
}

export interface DashboardDocuments {
  total: number;
  wip: number;
  shared: number;
  published: number;
  pending_transmittals: number;
}

export interface DashboardCommunication {
  open_rfis: number;
  overdue_rfis: number;
  open_submittals: number;
  open_tasks: number;
  next_meeting: string | null;
  unresolved_action_items: number;
}

export interface DashboardProcurement {
  active_pos: number;
  pending_delivery: number;
  total_committed: string;
}

export interface DashboardActivity {
  type: string;
  title: string;
  date: string;
  user?: string;
}

export interface ProjectDashboard {
  project: { id: string; name: string; status: string; phase: string | null; currency: string };
  budget: DashboardBudget;
  schedule: DashboardSchedule;
  quality: DashboardQuality;
  documents: DashboardDocuments;
  communication: DashboardCommunication;
  procurement: DashboardProcurement;
  recent_activity: DashboardActivity[];
  // Legacy flat fields
  boq_count: number;
  boq_total_value: number | string;
  position_count: number;
  punch_items: Record<string, number>;
}

/* ── Project setup wizard / profile (Slice 1+2) ──────────────────────── */

/** One preset card for the wizard's preset step. Mirrors backend
 *  `PresetRead`. `modules` is the resolved full set so the live preview
 *  renders without a second round-trip. */
export interface WizardPreset {
  id: string;
  icon: string;
  label_key: string;
  label_en: string;
  blurb_en: string;
  modules: string[];
  module_count: number;
}

/** Wizard answers → applied to a project. Mirrors backend `ProfileSpec`. */
export interface ProfileSpec {
  preset: string;
  activity: string[];
  phases: string[];
  role?: string | null;
  size?: string | null;
  region?: string | null;
  language?: string | null;
  extensions_enabled: string[];
  focus_mode_enabled: boolean;
  setup_completion?: Record<string, unknown>;
  /** Force a module on/off after scoring, e.g. {"finance": true}. */
  manual_overrides?: Record<string, boolean>;
}

export interface ProjectModule {
  module_name: string;
  enabled: boolean;
  tier: 'must' | 'recommended' | 'optional' | 'hidden';
  score: number;
  phase: string;
  source: string;
  ordinal?: number | null;
  why?: string | null;
}

export interface ProjectProfile {
  project_id: string;
  preset: string;
  activity: string[];
  phases: string[];
  role?: string | null;
  size?: string | null;
  region?: string | null;
  language?: string | null;
  extensions_enabled: string[];
  focus_mode_enabled: boolean;
  setup_completion: Record<string, unknown>;
}

export interface ProjectProfileResult {
  profile: ProjectProfile;
  modules: ProjectModule[];
  enabled_count: number;
  must_count: number;
}

/* ── Status history (#274) ───────────────────────────────────────────────
 * One immutable audit row per project status change. The backend returns
 * the list NEWEST-FIRST so the timeline reads top-to-bottom as "most
 * recent change first". `from_status` is null for the very first row
 * (project creation), `changed_by` is null for system/seed changes. */
export interface ProjectStatusHistoryEntry {
  id: string;
  project_id: string;
  from_status: string | null;
  to_status: string;
  changed_by: string | null;
  note: string | null;
  created_at: string;
}

/** What applying the default VAT rate to draft documents changed. */
export interface DefaultVatApplyResult {
  rate: string;
  purchase_orders_updated: number;
  invoices_updated: number;
}

export const projectsApi = {
  /** Metric or imperial, as the wizard pre-selects it for a country or region. */
  unitSystemDefault: (params: { country_code?: string | null; region?: string | null }) => {
    const q = new URLSearchParams();
    if (params.country_code) q.set('country_code', params.country_code);
    if (params.region) q.set('region', params.region);
    return apiGet<{ unit_system: 'metric' | 'imperial' }>(`/v1/projects/unit-system-default?${q.toString()}`);
  },
  /** States or provinces (ISO 3166-2) of a country or region; empty when none are listed. */
  subdivisions: (params: { country_code?: string | null; region?: string | null }) => {
    const q = new URLSearchParams();
    if (params.country_code) q.set('country_code', params.country_code);
    if (params.region) q.set('region', params.region);
    return apiGet<{ country_code: string | null; subdivisions: { code: string; name: string }[] }>(
      `/v1/projects/subdivisions?${q.toString()}`,
    );
  },
  // NOTE: kept as a zero-arg fn so it can be passed straight as a
  // react-query `queryFn` (callers do `queryFn: projectsApi.list`). For a
  // server-side status filter use `listByStatus` instead. Both read every
  // page; the server's default page is 50 projects.
  list: () => fetchProjectList<Project[]>(),
  /**
   * List projects filtered by status. Pass a concrete status (e.g.
   * 'archived') to return only those, or 'all' to include every status
   * (archived projects are excluded by the default `list`). The backend
   * accepts the `status` query param added for #274.
   */
  listByStatus: (status: string) => fetchProjectListByStatus<Project[]>(status),
  get: (id: string) => apiGet<Project>(`/v1/projects/${id}`),
  create: (data: CreateProjectData) => apiPost<Project>('/v1/projects/', data),
  update: (id: string, data: UpdateProjectData) =>
    apiPatch<Project>(`/v1/projects/${id}`, data),
  archive: (id: string) => apiDelete(`/v1/projects/${id}`),
  restore: (id: string) => apiPost<Project>(`/v1/projects/${id}/restore/`, {}),
  /**
   * Opt-in companion to changing the default VAT rate (issue #515): puts the
   * project's DRAFT purchase orders and invoices on its current default rate.
   * `previous_rate` is the rate they were written under, so an invoice line
   * at another rate keeps it. Nothing past draft is touched.
   */
  applyDefaultVatToDrafts: (id: string, previousRate: string | null) =>
    apiPost<DefaultVatApplyResult>(`/v1/projects/${id}/default-vat/apply-to-drafts/`, {
      previous_rate: previousRate,
    }),
  /**
   * Server-side deep-clone. The backend copies every column (incl.
   * WBS tree, milestones, match-settings, fx_rates, custom_units, VAT,
   * address, validation_rule_sets, custom_fields) inside one transaction
   * and returns the cloned project. Replaces the prior create+patch dance
   * that silently lost child collections and bespoke JSON fields.
   */
  duplicate: (id: string) =>
    apiPost<Project>(`/v1/projects/${id}/duplicate/`, {}),
  dashboard: (id: string) => apiGet<ProjectDashboard>(`/v1/projects/${id}/dashboard/`),

  /** Status-change audit trail for a project (newest-first). */
  statusHistory: (id: string) =>
    apiGet<ProjectStatusHistoryEntry[]>(`/v1/projects/${id}/status-history`),

  /* ── setup wizard / profile ─────────────────────────────────────── */
  wizardPresets: () => apiGet<WizardPreset[]>('/v1/projects/wizard/presets'),
  getProfile: (id: string) =>
    apiGet<ProjectProfileResult>(`/v1/projects/${id}/profile`),
  applyProfile: (id: string, spec: ProfileSpec) =>
    apiPost<ProjectProfileResult>(`/v1/projects/${id}/profile`, spec),
  recomputeProfile: (id: string) =>
    apiPost<ProjectProfileResult>(`/v1/projects/${id}/profile/recompute`, {}),
  setFocusMode: (id: string, enabled: boolean) =>
    apiPatch<ProjectProfileResult>(`/v1/projects/${id}/profile/focus-mode`, {
      focus_mode_enabled: enabled,
    }),
  listModules: (id: string) =>
    apiGet<ProjectModule[]>(`/v1/projects/${id}/modules`),

  /* ── compliance rule packs (Item #27) ──────────────────────────── */
  setComplianceRulePacks: (id: string, rulePackIds: string[]) =>
    apiPatch<Project>(`/v1/projects/${id}/compliance-rule-packs`, {
      rule_pack_ids: rulePackIds,
    }),
};
