// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Client of the estimate builder routes: trade templates, drag-to-move, live measurement
 * links with history, pricing mode per position, the client view and company layouts.
 * Quantities and money are strings, as everywhere in the bill.
 */

import type { MeasurementLink } from '@/features/takeoff/lib/takeoff-linked-drift';
import { apiDelete, apiGet, apiPost, type Page } from '@/shared/lib/api';

export interface TradeSubsection {
  ordinal: string;
  description: string;
}

export interface TradeSection {
  ordinal: string;
  description: string;
  subsections: TradeSubsection[];
}

export interface TradeTemplate {
  id: string;
  name: string;
  description: string;
  standard: string;
  icon: string;
  country: string | null;
  section_count: number;
  subsection_count: number;
  sections: TradeSection[];
}

export type PricingMode = 'unit_price' | 'resource_buildup';

export interface PricingModeResult {
  id: string;
  pricing_mode: PricingMode | null;
  modes: PricingMode[];
  unit_rate: string;
  total: string;
  /** Labour and equipment hours of the parked or active build-up, for the estimator only. */
  hours: Record<string, string>;
}

export interface QuantityHistoryEntry {
  id: string;
  old_quantity: string;
  new_quantity: string;
  unit: string;
  source: string;
  source_ref: string;
  changed_by: string | null;
  created_at: string | null;
}

export interface MeasurementSyncResult {
  counts: Record<string, number>;
  changed: { position_id: string; old_quantity: string; new_quantity: string }[];
  /** Linked lines left alone because one of their measurements cannot be summed. */
  skipped?: { position_id: string; ordinal: string; outcome: string; unit: string; measurement_id: string }[];
}

/** Answer of a one-position sync; `outcome` is changed / unchanged / skipped_*. */
export interface PositionSyncResult {
  outcome: string;
  old_quantity: string;
  new_quantity: string;
  unit: string;
  measurement_id: string;
  measurement_count?: number;
}

export interface BOQLayout {
  id: string;
  name: string;
  description: string;
  shared: boolean;
  owner_id: string;
  columns: Record<string, unknown>[];
}

export interface ClientViewRow {
  id: string;
  parent_id: string | null;
  ordinal: string;
  description: string;
  unit: string;
  quantity: string;
  unit_rate: string;
  total: string;
  is_section: boolean;
}

export const estimateToolsApi = {
  tradeTemplates: (country?: string | null) =>
    apiGet<Page<TradeTemplate>>(
      `/v1/boq/boqs/trade-templates/${country ? `?country=${encodeURIComponent(country)}` : ''}`,
    ),
  createFromTradeTemplate: (
    templateId: string,
    body: { project_id: string; boq_name?: string; country?: string | null },
  ) =>
    apiPost<{ boq_id: string; name: string; section_count: number }>(
      `/v1/boq/boqs/trade-templates/${encodeURIComponent(templateId)}/create/`,
      body,
    ),
  movePosition: (boqId: string, body: { position_id: string; parent_id: string | null; index: number }) =>
    apiPost<{ ok: boolean; order: string[] }>(`/v1/boq/boqs/${boqId}/positions/move/`, body),
  /** Every linked measurement of the bill. A line takes their sum, so all pages are read. */
  measurementLinks: async (boqId: string): Promise<MeasurementLink[]> => {
    const rows: MeasurementLink[] = [];
    for (;;) {
      const page = await apiGet<Page<MeasurementLink>>(
        `/v1/boq/boqs/${boqId}/measurement-links/${rows.length ? `?offset=${rows.length}` : ''}`,
      );
      rows.push(...page.items);
      if (page.items.length === 0 || rows.length >= page.total) return rows;
    }
  },
  syncMeasurementLinks: (boqId: string) =>
    apiPost<MeasurementSyncResult>(`/v1/boq/boqs/${boqId}/measurement-links/sync/`, {}),
  /** "Update from takeoff": the linked measurement(s) overwrite the position quantity, hand edit included. */
  updateFromTakeoff: (positionId: string) =>
    apiPost<PositionSyncResult>(`/v1/boq/positions/${positionId}/measurement-link/sync/?force=true`, {}),
  quantityHistory: (positionId: string) =>
    apiGet<Page<QuantityHistoryEntry>>(`/v1/boq/positions/${positionId}/quantity-history/`),
  setPricingMode: (
    positionId: string,
    body: { mode: PricingMode; unit_rate?: string; source?: Record<string, unknown> },
  ) => apiPost<PricingModeResult>(`/v1/boq/positions/${positionId}/pricing-mode/`, body),
  clientView: (boqId: string) =>
    apiGet<{ boq_id: string; name: string; positions: ClientViewRow[] }>(`/v1/boq/boqs/${boqId}/client-view/`),
  layouts: () => apiGet<Page<BOQLayout>>('/v1/boq/boq-layouts/'),
  saveLayout: (body: { name: string; boq_id: string; description?: string; shared?: boolean }) =>
    apiPost<BOQLayout>('/v1/boq/boq-layouts/', body),
  applyLayout: (layoutId: string, body: { boq_id: string; replace?: boolean }) =>
    apiPost<{ columns: Record<string, unknown>[]; added: string[]; kept: string[] }>(
      `/v1/boq/boq-layouts/${layoutId}/apply/`,
      body,
    ),
  deleteLayout: (layoutId: string) => apiDelete(`/v1/boq/boq-layouts/${layoutId}/`),
};
