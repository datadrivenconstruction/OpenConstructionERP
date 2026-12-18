// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { dockLayout, type DockLayout } from '@/features/takeoff/lib/takeoff-dock-layout';

/** Width of the layers and details panel at lg (Tailwind w-80). */
export const DWG_SIDE_PANEL_WIDTH = 320;
export const DWG_CHAT_OPEN_KEY = 'dwg_takeoff.showChat';

/**
 * Same rule as the PDF takeoff: the drawing keeps 60% of the row when the
 * chat opens, the side panel gives way first, then the chat floats.
 */
export function dwgChatDock(opts: { workspace: number; chat: number; panelOpen: boolean; chatOpen: boolean }): DockLayout {
  return dockLayout({
    workspace: opts.workspace,
    ledger: DWG_SIDE_PANEL_WIDTH,
    chat: opts.chat,
    ledgerOpen: opts.panelOpen,
    chatOpen: opts.chatOpen,
  });
}

export function readDwgChatOpen(): boolean {
  try {
    return localStorage.getItem(DWG_CHAT_OPEN_KEY) === 'true';
  } catch {
    return false;
  }
}

/** What the DWG takeoff shows right now, for the global chat: units, layers, selection, measurements. */
export function dwgChatState(opts: {
  units: string | null | undefined;
  /** Metres per drawing unit the viewer measures with (scale denominator times the unit factor). */
  metresPerUnit?: number;
  /** Measurement system of the values on screen. */
  displayUnits?: 'metric' | 'imperial';
  layers: readonly string[];
  visibleLayers: ReadonlySet<string>;
  selected: readonly { type: string; layer: string }[];
  annotations: readonly { measurement_value: number | null; linked_boq_position_id: string | null }[];
}): Record<string, unknown> {
  const measured = opts.annotations.filter((a) => a.measurement_value != null);
  const hidden = opts.layers.filter((name) => opts.visibleLayers.size > 0 && !opts.visibleLayers.has(name));
  return {
    units: opts.units ?? 'unknown',
    ...(opts.metresPerUnit && Number.isFinite(opts.metresPerUnit) ? { metres_per_unit: opts.metresPerUnit } : {}),
    ...(opts.displayUnits ? { display_units: opts.displayUnits } : {}),
    layers_total: opts.layers.length,
    layers_hidden: hidden,
    selected_count: opts.selected.length,
    selected_types: [...new Set(opts.selected.map((e) => e.type))],
    selected_layers: [...new Set(opts.selected.map((e) => e.layer))],
    measurements_total: measured.length,
    measurements_linked_to_boq: measured.filter((a) => Boolean(a.linked_boq_position_id)).length,
  };
}
