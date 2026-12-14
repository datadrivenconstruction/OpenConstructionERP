// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Server state of Menu Studio (React Query). The company menu is read by every
// signed-in user; publishing, restoring and importing are admin actions the
// server refuses for anyone else.

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiGet, apiPost, apiPut } from '@/shared/lib/api';
import { useAuthStore } from '@/stores/useAuthStore';
import type { Density, MenuDoc } from './composeMenu';

const BASE = '/v1/menu-studio';
export const COMPANY_MENU_KEY = ['menu-studio', 'company'] as const;
export const MENU_VERSIONS_KEY = ['menu-studio', 'versions'] as const;

export interface PersonalMenu {
  density: Density | null;
  role: string | null;
  seen_version: number | null;
}

export interface CompanyMenuResponse {
  version: number | null;
  published_at: string | null;
  payload: MenuDoc | null;
  effective: MenuDoc | null;
  personal: PersonalMenu;
  can_publish: boolean;
}

export interface Finding {
  rule_id: string;
  severity: string;
  message: string;
  suggestion?: string | null;
  details?: Record<string, unknown>;
}

export interface MenuDiff {
  added: string[];
  removed: string[];
  renamed: string[];
  reordered: string[];
  skipped: string[];
}

export interface MenuVersion {
  id: string;
  version: number;
  note: string;
  restored_from: number | null;
  created_by: string | null;
  created_at: string;
  added: number;
  removed: number;
}

export interface PublishResponse {
  version: MenuVersion;
  findings: Finding[];
  diff: MenuDiff;
}

export interface ImportResponse {
  dry_run: boolean;
  valid: boolean;
  findings: Finding[];
  diff: MenuDiff;
  payload: MenuDoc | null;
  version: MenuVersion | null;
}

export interface PackMenuRecommendation {
  module: string;
  reason_key: string;
  reason: string;
  standard: string;
}

export interface PackMenuTemplate {
  id: string;
  name_key: string;
  name: string;
  for_presets: string[];
  modules: string[];
}

export interface PackMenuData {
  slug: string | null;
  country: string | null;
  menu_recommendations: PackMenuRecommendation[];
  menu_templates: PackMenuTemplate[];
  menu_labels: Record<string, Record<string, string>>;
}

/** The live company menu and what this person sees of it. */
export function useCompanyMenu() {
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);
  return useQuery({
    queryKey: COMPANY_MENU_KEY,
    queryFn: () => apiGet<CompanyMenuResponse>(`${BASE}/company/`),
    enabled: isAuthenticated,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

export function useMenuVersions(enabled = true) {
  return useQuery({
    queryKey: MENU_VERSIONS_KEY,
    queryFn: () => apiGet<MenuVersion[]>(`${BASE}/company/versions/`),
    enabled,
  });
}

/** Menu data a country pack declares: the active pack, or `slug` while choosing a country. */
export function usePackMenuData(slug?: string | null) {
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);
  return useQuery({
    queryKey: ['menu-studio', 'pack', slug ?? 'active'],
    queryFn: () => apiGet<PackMenuData>(`${BASE}/pack/${slug ? `?slug=${encodeURIComponent(slug)}` : ''}`),
    enabled: isAuthenticated,
    staleTime: 30 * 60_000,
    retry: false,
  });
}

function useInvalidate() {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: COMPANY_MENU_KEY });
    void qc.invalidateQueries({ queryKey: MENU_VERSIONS_KEY });
  };
}

export function usePublishMenu() {
  const done = useInvalidate();
  return useMutation({
    mutationFn: (body: { payload: MenuDoc; note?: string }) =>
      apiPost<PublishResponse>(`${BASE}/company/versions/`, body),
    onSuccess: done,
  });
}

export function useRestoreVersion() {
  const done = useInvalidate();
  return useMutation({
    mutationFn: (id: string) => apiPost<PublishResponse>(`${BASE}/company/versions/${id}/restore/`, undefined),
    onSuccess: done,
  });
}

export function useImportMenu() {
  const done = useInvalidate();
  return useMutation({
    mutationFn: ({ doc, dryRun }: { doc: unknown; dryRun: boolean }) =>
      apiPost<ImportResponse>(`${BASE}/company/import/?dry_run=${dryRun ? 'true' : 'false'}`, doc),
    onSuccess: (data) => {
      if (!data.dry_run) done();
    },
  });
}

export function useSavePersonalMenu() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: PersonalMenu) => apiPut<PersonalMenu>(`${BASE}/me/`, body),
    onSuccess: () => void qc.invalidateQueries({ queryKey: COMPANY_MENU_KEY }),
  });
}

export function exportMenuUrl(): string {
  return `/api${BASE}/company/export/`;
}
