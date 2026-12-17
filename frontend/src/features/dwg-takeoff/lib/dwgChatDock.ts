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
