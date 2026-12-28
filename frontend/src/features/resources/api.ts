// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * API helpers for the Resources module.
 *
 * Backed by /api/v1/resources/ — see backend/app/modules/resources/router.py
 */

import { apiGet, apiPost, apiPatch, apiDelete, type Page } from '@/shared/lib/api';

/* ── Types ─────────────────────────────────────────────────────────────── */

export type ResourceType = 'person' | 'crew' | 'equipment' | 'subcontractor';
export type ResourceStatus = 'active' | 'inactive' | 'on_leave';
export type AssignmentStatus =
  | 'proposed'
  | 'confirmed'
  | 'in_progress'
  | 'completed'
  | 'cancelled';
export type RequestStatus = 'open' | 'fulfilled' | 'cancelled';
export type RequestPriority = 'low' | 'med' | 'high' | 'critical';
export type WindowType = 'available' | 'unavailable' | 'holiday' | 'sick';
export type SkillCategory = 'trade' | 'certification' | 'language' | 'other';

export interface Resource {
  id: string;
  code: string;
  name: string;
  resource_type: ResourceType;
  home_project_id?: string | null;
  contact_id?: string | null;
  default_cost_rate: number | string;
  currency: string;
  status: ResourceStatus;
  avatar_url?: string | null;
  notes: string;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface Skill {
  id: string;
  code: string;
  name: string;
  category: SkillCategory;
  description: string;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface ResourceSkill {
  id: string;
  resource_id: string;
  skill_id: string;
  level: 'basic' | 'competent' | 'expert';
  acquired_at?: string | null;
  expires_at?: string | null;
  notes: string;
  created_at: string;
  updated_at: string;
}

export interface Certification {
  id: string;
  resource_id: string;
  cert_type: string;
  cert_number?: string | null;
  issued_by?: string | null;
  issue_date?: string | null;
  valid_until?: string | null;
  document_url?: string | null;
  status: 'valid' | 'expired' | 'revoked';
  notes: string;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface AvailabilityWindow {
  id: string;
  resource_id: string;
  window_type: WindowType;
  start_at: string;
  end_at: string;
  recurrence_rule?: string | null;
  note: string;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

/** Hours of one assignment against its plan. ``remaining_h`` null: nobody estimated them, so no forecast. */
export interface AssignmentEffort {
  actual_h: number | string;
  remaining_h: number | string | null;
  forecast_h: number | string | null;
  difference_h: number | string | null;
  difference_pct: number | string | null;
  warnings: string[];
}

export interface Assignment {
  id: string;
  resource_id: string;
  project_id?: string | null;
  /** Human-readable project label - populated by the board endpoint only. */
  project_name?: string;
  task_id?: string | null;
  /** Human-readable task label - populated by the board endpoint only. */
  task_name?: string;
  /** Schedule activity (the Gantt row) this booking staffs, when it names one.
   *  There is no matching ``activity_name``: no endpoint resolves one, so the
   *  UI labels the link generically rather than inventing a name. */
  activity_id?: string | null;
  work_order_id?: string | null;
  /** Manual actual hours; when set it wins over approved Field Time hours. */
  actual_override_h?: number | string | null;
  planned_effort_h?: number | string | null;
  remaining_effort_h?: number | string | null;
  /** Populated by the board endpoint only. */
  effort?: AssignmentEffort | null;
  start_at: string;
  end_at: string;
  allocation_percent: number;
  status: AssignmentStatus;
  cost_rate: number | string;
  currency: string;
  notes: string;
  created_by?: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface ResourceRequest {
  id: string;
  project_id: string;
  requested_by?: string | null;
  title: string;
  description: string;
  required_skills: string[];
  start_at: string;
  end_at: string;
  quantity: number;
  priority: RequestPriority;
  status: RequestStatus;
  fulfilled_assignment_id?: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface ConflictDetail {
  resource_id: string;
  conflicting_assignment_id?: string | null;
  reason: string;
  overlap_start?: string | null;
  overlap_end?: string | null;
  total_allocation_percent?: number | null;
}

export interface BoardConflict {
  resource_id: string;
  resource_name: string;
  conflicts: ConflictDetail[];
}

export interface BoardEntry {
  resource: Resource;
  assignments: Assignment[];
  /** Primary phone of the linked contact, when there is one. */
  phone?: string | null;
}

export interface BoardResponse {
  period_start: string;
  period_end: string;
  project_id?: string | null;
  entries: BoardEntry[];
}

export interface UtilizationResponse {
  resource_id: string;
  period_start: string;
  period_end: string;
  utilization_percent: number;
  hours_assigned: number;
  hours_available: number;
}

export interface ResourceDashboard {
  resource: Resource;
  active_assignments: Assignment[];
  upcoming_assignments: Assignment[];
  certifications: Certification[];
  skills: ResourceSkill[];
  expiring_certifications_count: number;
  utilization_30d: UtilizationResponse | null;
}

export interface ProposeAssignmentPayload {
  resource_id: string;
  project_id?: string | null;
  task_id?: string | null;
  activity_id?: string | null;
  start_at: string;
  end_at: string;
  allocation_percent?: number;
  planned_effort_h?: string | null;
  remaining_effort_h?: string | null;
  required_skills?: string[];
  cost_rate?: number | string;
  currency?: string;
  notes?: string;
}

export interface CreateResourcePayload {
  code: string;
  name: string;
  resource_type?: ResourceType;
  default_cost_rate?: number | string;
  currency?: string;
  status?: ResourceStatus;
  notes?: string;
}

export interface CreateRequestPayload {
  project_id: string;
  title: string;
  description?: string;
  required_skills?: string[];
  start_at: string;
  end_at: string;
  quantity?: number;
  priority?: RequestPriority;
}

/* ── Resources ──────────────────────────────────────────────────────────── */

/**
 * List resources. Pass `project_id` on a site surface: the server then
 * returns the crews homed on that project plus the unhomed company pool,
 * instead of every resource on the install.
 *
 * Answers with a page. `total` counts what the filters matched, so a picker
 * asking for 500 can tell the reader whether 500 was all of them. There is a
 * second `listResources` in features/schedule-advanced/api.ts reading this
 * same route, and it moved in the same commit; migrating one and not the
 * other would leave a caller decoding an envelope as an array.
 */
export function listResources(params?: {
  type?: ResourceType | '';
  status?: ResourceStatus | '';
  project_id?: string;
  offset?: number;
  limit?: number;
}): Promise<Page<Resource>> {
  const qs = new URLSearchParams();
  if (params?.type) qs.set('type', params.type);
  if (params?.status) qs.set('status', params.status);
  if (params?.project_id) qs.set('project_id', params.project_id);
  if (params?.offset !== undefined) qs.set('offset', String(params.offset));
  if (params?.limit !== undefined) qs.set('limit', String(params.limit));
  const q = qs.toString();
  /* The `?` sits inside the template rather than in a `${q ? `?${q}` : ''}`
     suffix. That idiom puts a space inside the string literal, and the URL
     scan in scripts/check_page_envelope_consumers.py stops at the first
     whitespace, so the route would be invisible to the gate and could go half
     migrated with nothing reported. A trailing `?` with an empty query is a
     valid URL and parses as no query at all. */
  return apiGet<Page<Resource>>(`/v1/resources/resources/?${q}`);
}

export function getResource(id: string): Promise<Resource> {
  return apiGet<Resource>(`/v1/resources/resources/${id}`);
}

export function createResource(data: CreateResourcePayload): Promise<Resource> {
  return apiPost<Resource>('/v1/resources/resources/', data);
}

export function updateResource(
  id: string,
  data: Partial<CreateResourcePayload>,
): Promise<Resource> {
  return apiPatch<Resource>(`/v1/resources/resources/${id}`, data);
}

export function deleteResource(id: string): Promise<void> {
  return apiDelete(`/v1/resources/resources/${id}`);
}

export function getResourceDashboard(id: string): Promise<ResourceDashboard> {
  return apiGet<ResourceDashboard>(`/v1/resources/resources/${id}/dashboard`);
}

/* ── Skills ─────────────────────────────────────────────────────────────── */

export function listSkills(params?: { category?: string; limit?: number }): Promise<Skill[]> {
  const qs = new URLSearchParams();
  if (params?.category) qs.set('category', params.category);
  if (params?.limit !== undefined) qs.set('limit', String(params.limit));
  const q = qs.toString();
  return apiGet<Skill[]>(`/v1/resources/skills/${q ? `?${q}` : ''}`);
}

/* ── Assignments ────────────────────────────────────────────────────────── */

export function listAssignmentsForResource(
  resourceId: string,
  params?: { status?: AssignmentStatus | ''; activity_id?: string; limit?: number },
): Promise<Assignment[]> {
  const qs = new URLSearchParams();
  qs.set('resource_id', resourceId);
  if (params?.status) qs.set('status', params.status);
  if (params?.activity_id) qs.set('activity_id', params.activity_id);
  if (params?.limit !== undefined) qs.set('limit', String(params.limit));
  return apiGet<Assignment[]>(`/v1/resources/assignments/?${qs.toString()}`);
}

/**
 * Every booking made against one schedule activity.
 *
 * ``project_id`` is required by the endpoint, not optional: it is the scope the
 * caller's access is checked against, so an activity id on its own cannot be
 * used to read another tenant's bookings.
 */
export function listAssignmentsForActivity(
  activityId: string,
  params: { project_id: string; status?: AssignmentStatus | ''; limit?: number },
): Promise<Assignment[]> {
  const qs = new URLSearchParams();
  qs.set('project_id', params.project_id);
  if (params.status) qs.set('status', params.status);
  if (params.limit !== undefined) qs.set('limit', String(params.limit));
  return apiGet<Assignment[]>(
    `/v1/resources/assignments/by-activity/${encodeURIComponent(activityId)}?${qs.toString()}`,
  );
}

/**
 * Every booking in one project that names a schedule activity, all pages.
 *
 * One request per 500 bookings instead of one per activity, so a large
 * schedule grid no longer fires a request for every row.
 */
export async function listAssignmentsForProject(projectId: string): Promise<Assignment[]> {
  const out: Assignment[] = [];
  for (let offset = 0; ; offset += 500) {
    const page = await apiGet<Page<Assignment>>(
      `/v1/resources/assignments/by-project/?project_id=${encodeURIComponent(projectId)}&linked_to_activity=true&offset=${offset}&limit=500`,
    );
    out.push(...page.items);
    if (page.items.length === 0 || out.length >= page.total) return out;
  }
}

export function proposeAssignment(
  data: ProposeAssignmentPayload,
): Promise<Assignment> {
  return apiPost<Assignment>('/v1/resources/assignments/propose', data);
}

export function confirmAssignment(id: string): Promise<Assignment> {
  return apiPost<Assignment>(`/v1/resources/assignments/${id}/confirm`, {});
}

export function cancelAssignment(id: string, reason = ''): Promise<Assignment> {
  const qs = reason ? `?reason=${encodeURIComponent(reason)}` : '';
  return apiPost<Assignment>(`/v1/resources/assignments/${id}/cancel${qs}`, {});
}

export function completeAssignment(id: string): Promise<Assignment> {
  return apiPost<Assignment>(`/v1/resources/assignments/${id}/complete`, {});
}

/** Partial update for an existing assignment.
 *
 *  The backend applies the patch with ``exclude_unset``, so omitting a key
 *  leaves the stored value alone while sending an explicit ``null`` clears it -
 *  that is how the project and activity pickers unset a link. */
export interface UpdateAssignmentPayload {
  project_id?: string | null;
  task_id?: string | null;
  activity_id?: string | null;
  start_at?: string;
  end_at?: string;
  allocation_percent?: number;
  status?: AssignmentStatus;
  actual_override_h?: number | string | null;
  planned_effort_h?: string | null;
  remaining_effort_h?: string | null;
  cost_rate?: number | string;
  currency?: string;
  notes?: string;
}

export interface AssignmentActualHours {
  assignment_id: string;
  field_time_h: number | string;
  override_h: number | string | null;
  actual_h: number | string;
  source: 'manual' | 'field_time' | 'none';
}

export function getAssignmentActualHours(id: string): Promise<AssignmentActualHours> {
  return apiGet<AssignmentActualHours>(`/v1/resources/assignments/${id}/actual-hours`);
}

export function updateAssignment(
  id: string,
  data: UpdateAssignmentPayload,
): Promise<Assignment> {
  return apiPatch<Assignment>(`/v1/resources/assignments/${id}`, data);
}

export function deleteAssignment(id: string): Promise<void> {
  return apiDelete(`/v1/resources/assignments/${id}`);
}

/* ── Requests ───────────────────────────────────────────────────────────── */

export function listRequests(params: {
  project_id: string;
  status?: RequestStatus | '';
  limit?: number;
}): Promise<ResourceRequest[]> {
  const qs = new URLSearchParams();
  qs.set('project_id', params.project_id);
  if (params.status) qs.set('status', params.status);
  if (params.limit !== undefined) qs.set('limit', String(params.limit));
  return apiGet<ResourceRequest[]>(`/v1/resources/requests/?${qs.toString()}`);
}

export function createRequest(data: CreateRequestPayload): Promise<ResourceRequest> {
  return apiPost<ResourceRequest>('/v1/resources/requests/', data);
}

export interface UpdateRequestPayload {
  title?: string;
  description?: string;
  required_skills?: string[];
  start_at?: string;
  end_at?: string;
  quantity?: number;
  priority?: RequestPriority;
  status?: RequestStatus;
}

export function updateRequest(
  id: string,
  data: UpdateRequestPayload,
): Promise<ResourceRequest> {
  return apiPatch<ResourceRequest>(`/v1/resources/requests/${id}`, data);
}

export function deleteRequest(id: string): Promise<void> {
  return apiDelete(`/v1/resources/requests/${id}`);
}

export function fulfillRequest(
  id: string,
  payload: {
    resource_id: string;
    cost_rate?: number | string;
    currency?: string;
    allocation_percent?: number;
    notes?: string;
  },
): Promise<Assignment> {
  return apiPost<Assignment>(`/v1/resources/requests/${id}/fulfill`, payload);
}

/* ── Availability / Time off ────────────────────────────────────────────── */

export function listWindows(
  resourceId: string,
  params?: { start_at?: string; end_at?: string },
): Promise<AvailabilityWindow[]> {
  const qs = new URLSearchParams();
  qs.set('resource_id', resourceId);
  if (params?.start_at) qs.set('start_at', params.start_at);
  if (params?.end_at) qs.set('end_at', params.end_at);
  return apiGet<AvailabilityWindow[]>(`/v1/resources/availability/?${qs.toString()}`);
}

/* ── Board / conflicts ──────────────────────────────────────────────────── */

export function getBoard(params: {
  start: string;
  end: string;
  project_id?: string;
}): Promise<BoardResponse> {
  const qs = new URLSearchParams();
  qs.set('start', params.start);
  qs.set('end', params.end);
  if (params.project_id) qs.set('project_id', params.project_id);
  return apiGet<BoardResponse>(`/v1/resources/board/?${qs.toString()}`);
}

export function listBoardConflicts(params: {
  start: string;
  end: string;
}): Promise<BoardConflict[]> {
  const qs = new URLSearchParams();
  qs.set('start', params.start);
  qs.set('end', params.end);
  return apiGet<BoardConflict[]>(`/v1/resources/board/conflicts?${qs.toString()}`);
}

export interface BulkAssignmentEdit {
  ids: string[];
  priority?: number;
  status?: 'confirmed' | 'in_progress' | 'completed' | 'cancelled';
  shift_days?: number;
}

export interface BulkEditResult {
  updated: Assignment[];
  failed: { id: string; code: string; message: string }[];
}

/** Set priority/status or shift the window of many bookings; rows that cannot change come back under ``failed``. */
export function bulkUpdateAssignments(body: BulkAssignmentEdit): Promise<BulkEditResult> {
  return apiPost<BulkEditResult>('/v1/resources/assignments/bulk-update', body);
}
