// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Project organisations API (ISO 19650 parties on a project). */

import { apiDelete, apiGet, apiPatch, apiPost } from '@/shared/lib/api';

export const ORG_ROLES = ['appointing_party', 'lead_appointed_party', 'appointed_party'] as const;
export type OrgRole = (typeof ORG_ROLES)[number];

export interface OrganisationMember {
  user_id: string;
  email: string;
  full_name: string;
  role: 'lead' | 'member' | string;
}

export interface ProjectOrganisation {
  id: string;
  project_id: string;
  name: string;
  code: string;
  role: OrgRole;
  status: 'invited' | 'active' | 'removed';
  contact_id: string | null;
  team_id: string | null;
  lead_user_id: string | null;
  members: OrganisationMember[];
  container_count: number;
  warnings: string[];
}

export interface OrgRoleEntry {
  key: OrgRole;
  can_manage_organisations: boolean;
  states: Record<string, 'own' | 'all'>;
  gates: string[];
}

export interface MyOrganisation {
  organisation: ProjectOrganisation | null;
  bypass: boolean;
  can_manage: boolean;
}

export interface OrganisationInvitePayload {
  project_id: string;
  name: string;
  code: string;
  role: OrgRole;
  lead_user_id?: string;
}

const BASE = '/v1/cde/organisations';

export const cdeOrgApi = {
  list: (projectId: string) =>
    apiGet<{ items: ProjectOrganisation[] }>(`${BASE}/?project_id=${projectId}`).then((r) => r.items),
  mine: (projectId: string) => apiGet<MyOrganisation>(`${BASE}/mine/?project_id=${projectId}`),
  roles: () => apiGet<OrgRoleEntry[]>(`${BASE}/roles/`),
  invite: (payload: OrganisationInvitePayload) => apiPost<ProjectOrganisation, OrganisationInvitePayload>(`${BASE}/`, payload),
  update: (id: string, payload: Partial<OrganisationInvitePayload>) =>
    apiPatch<ProjectOrganisation, Partial<OrganisationInvitePayload>>(`${BASE}/${id}`, payload),
  accept: (id: string) => apiPost<ProjectOrganisation>(`${BASE}/${id}/accept/`),
  remove: (id: string) => apiDelete(`${BASE}/${id}`),
  addMember: (id: string, userId: string, role: 'lead' | 'member' = 'member') =>
    apiPost<ProjectOrganisation, { user_id: string; role: string }>(`${BASE}/${id}/members/`, { user_id: userId, role }),
  removeMember: (id: string, userId: string) => apiDelete(`${BASE}/${id}/members/${userId}`),
};
