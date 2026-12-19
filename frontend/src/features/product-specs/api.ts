// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * API helpers for product specs. Money arrives as JSON strings (Decimal on the
 * backend); never do arithmetic on them as strings.
 */

import { apiDelete, apiGet, apiPatch, apiPost, apiPut, type Page } from '@/shared/lib/api';

export type SpecStatus = 'placeholder' | 'candidates' | 'approved' | 'procured';
export type SpecType = 'performance' | 'proprietary' | 'proprietary_or_equal' | 'descriptive';
export type Constraint = 'min' | 'max' | 'equals' | 'in' | 'between' | 'exists';
export type ParamResult = 'pass' | 'fail' | 'unknown';

export interface RequiredParam {
  name: string;
  constraint: Constraint;
  value: unknown;
  unit: string;
  mandatory?: boolean;
  evidence_type?: string;
}

export interface ParamCheck extends RequiredParam {
  actual: unknown;
  result: ParamResult;
  reason: string;
}

export interface Evidence {
  id: string;
  candidate_id: string;
  evidence_type: string;
  ref: string;
  issuer: string | null;
  valid_until: string | null;
  attachment_id: string | null;
  created_at: string;
}

export interface DerivedRule {
  derived_code: string;
  description?: string;
  unit?: string;
  basis?: 'per_unit' | 'per_m2' | 'per_m' | 'per_piece' | 'per_perimeter';
  factor?: string | null;
  waste_pct?: string;
  source?: string;
  component_id?: string | null;
}

export interface DerivedLine extends DerivedRule {
  quantity: string | null;
  applied: boolean;
}

export interface ProductSpecSettings {
  price_unconfirmed_at_benchmark: boolean;
  cutoff_stage: 'concept' | 'design' | 'tender' | 'construction' | 'handover';
  client_approval_threshold_pct: string;
  public_procurement: boolean;
}

export interface PositionSpecRef {
  id: string;
  code: string;
  status: SpecStatus;
}

export interface Candidate {
  id: string;
  spec_id: string;
  catalog_item_id: string | null;
  item_sku: string;
  item_name: string;
  unit_rate: string | null;
  currency: string;
  compliance: { overall?: ParamResult; params?: ParamCheck[] };
  confidence: string | null;
  added_by: string | null;
  decision: 'pending' | 'accepted' | 'rejected';
  decision_reason: string | null;
  evidence?: Evidence[];
  missing_evidence?: string[];
  created_at: string;
}

export interface ProductSpec {
  id: string;
  project_id: string;
  code: string;
  name: string;
  classification_ref: string | null;
  spec_type: SpecType;
  unit: string;
  required_params: RequiredParam[];
  benchmark_unit_rate: string | null;
  currency: string;
  rate_source: string | null;
  status: SpecStatus;
  approved_item_id: string | null;
  approved_candidate_id: string | null;
  approved_unit_rate: string | null;
  approved_by: string | null;
  approved_at: string | null;
  override_reason: string | null;
  submittal_id: string | null;
  notes: string | null;
  position_ids: string[];
  candidates: Candidate[];
  allowance_id?: string | null;
  derived_rules?: DerivedRule[];
  client_approval?: 'required' | 'approved' | null;
  client_approval_ref?: string | null;
  created_at: string;
  updated_at: string;
}

export interface SpecEvent {
  id: string;
  action: 'approved' | 'supplier_changed' | 'rate_changed' | 'procured' | 'client_approved' | 'sent_for_approval';
  from_item_id: string | null;
  to_item_id: string | null;
  unit_rate: string | null;
  reason: string | null;
  actor_id: string | null;
  payload: {
    variance?: string | null;
    variance_pct?: string | null;
    compliance?: string;
    fx_rate?: string;
    fx_from?: string;
    client_approval?: string;
  };
  created_at: string;
}

export interface ExposureBucket {
  currency: string;
  unconfirmed_count: number;
  unconfirmed_at_benchmark: string;
  unpriced_count: number;
  approved_count: number;
  approved_cost: string;
  approved_at_benchmark: string;
  variance: string;
  swap_variance: string;
  allowance_held?: string;
  allowance_drawn?: string;
}

export interface Exposure {
  project_id: string;
  status_counts: Record<SpecStatus, number>;
  by_currency: ExposureBucket[];
}

export interface DerivedPosition {
  position_id: string;
  ordinal: string;
  description: string;
  unit: string;
  quantity: string;
  assembly_id: string | null;
  spec_codes: string[];
  components: {
    component_id: string | null;
    description: string;
    resource_type: string | null;
    unit: string;
    quantity: string;
    quantity_formula: string | null;
  }[];
}

export interface CreateSpecPayload {
  project_id: string;
  code: string;
  name: string;
  spec_type: SpecType;
  unit: string;
  benchmark_unit_rate: string | null;
  currency: string;
  rate_source?: string | null;
  required_params: RequiredParam[];
  position_ids?: string[];
  classification_ref?: string | null;
}

export interface ApprovePayload {
  candidate_id: string;
  override_reason?: string | null;
  change_reason?: string | null;
  fx_rate?: string | null;
}

export interface EvidencePayload {
  evidence_type: string;
  ref: string;
  issuer?: string | null;
  valid_until?: string | null;
}

export const productSpecsApi = {
  list: (projectId: string) =>
    apiGet<{ items: ProductSpec[] }>(`/v1/product-specs/specs/?project_id=${encodeURIComponent(projectId)}`).then((p) => p.items),
  get: (id: string) => apiGet<ProductSpec>(`/v1/product-specs/specs/${id}`),
  create: (body: CreateSpecPayload) => apiPost<ProductSpec, CreateSpecPayload>(`/v1/product-specs/specs/`, body),
  update: (id: string, body: Partial<CreateSpecPayload>) =>
    apiPatch<ProductSpec, Partial<CreateSpecPayload>>(`/v1/product-specs/specs/${id}`, body),
  remove: (id: string) => apiDelete(`/v1/product-specs/specs/${id}`),
  addCandidate: (id: string, catalogItemId: string) =>
    apiPost<ProductSpec>(`/v1/product-specs/specs/${id}/candidates`, { catalog_item_id: catalogItemId }),
  reject: (id: string, candidateId: string, reason: string) =>
    apiPost<ProductSpec>(`/v1/product-specs/specs/${id}/candidates/${candidateId}/reject`, { reason }),
  approve: (id: string, body: ApprovePayload) => apiPost<ProductSpec, ApprovePayload>(`/v1/product-specs/specs/${id}/approve`, body),
  addEvidence: (id: string, candidateId: string, body: EvidencePayload) =>
    apiPost<ProductSpec, EvidencePayload>(`/v1/product-specs/specs/${id}/candidates/${candidateId}/evidence`, body),
  removeEvidence: (id: string, candidateId: string, evidenceId: string) =>
    apiDelete(`/v1/product-specs/specs/${id}/candidates/${candidateId}/evidence/${evidenceId}`),
  clientApprove: (id: string, reference: string) =>
    apiPost<ProductSpec>(`/v1/product-specs/specs/${id}/client-approval`, { reference }),
  derived: (id: string) =>
    apiGet<{ spec_id: string; parent_quantity: string; lines: DerivedLine[] }>(`/v1/product-specs/specs/${id}/derived`),
  linkPositions: (id: string, positionIds: string[]) =>
    apiPost<ProductSpec>(`/v1/product-specs/specs/${id}/positions`, { position_ids: positionIds }),
  specsByPosition: (projectId: string) =>
    apiGet<Record<string, PositionSpecRef[]>>(`/v1/product-specs/positions/specs?project_id=${encodeURIComponent(projectId)}`),
  settings: (projectId: string) =>
    apiGet<ProductSpecSettings>(`/v1/product-specs/settings?project_id=${encodeURIComponent(projectId)}`),
  saveSettings: (projectId: string, body: ProductSpecSettings) =>
    apiPut<ProductSpecSettings, ProductSpecSettings>(`/v1/product-specs/settings?project_id=${encodeURIComponent(projectId)}`, body),
  procure: (id: string) => apiPost<ProductSpec>(`/v1/product-specs/specs/${id}/procure`, {}),
  sendForApproval: (id: string, candidateId: string) =>
    apiPost<ProductSpec>(`/v1/product-specs/specs/${id}/send-for-approval`, { candidate_id: candidateId }),
  updateDerivedRules: (id: string, rules: DerivedRule[]) =>
    apiPatch<ProductSpec, { derived_rules: DerivedRule[] }>(`/v1/product-specs/specs/${id}`, { derived_rules: rules }),
  events: (id: string) => apiGet<{ items: SpecEvent[] }>(`/v1/product-specs/specs/${id}/events`).then((p) => p.items),
  exposure: (projectId: string) =>
    apiGet<Exposure>(`/v1/product-specs/exposure?project_id=${encodeURIComponent(projectId)}`),
  derivedItems: (elementId: string) =>
    apiGet<{ element_id: string; positions: DerivedPosition[] }>(`/v1/product-specs/elements/${elementId}/derived-items`),
  positionElements: (positionId: string) =>
    apiGet<{ element_ids: string[]; stable_ids: string[] }>(`/v1/product-specs/positions/${positionId}/elements`),
  searchCatalog: (search: string) =>
    apiGet<Page<CatalogHit>>(
      `/v1/supplier-catalogs/catalog-items?limit=20&search=${encodeURIComponent(search)}`,
    ),
};

export interface CatalogHit {
  id: string;
  sku: string;
  name: string;
  manufacturer?: string | null;
  unit_of_measure?: string;
}
