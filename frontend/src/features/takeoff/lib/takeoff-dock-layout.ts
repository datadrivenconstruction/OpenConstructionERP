// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The drawing keeps at least 60% of the takeoff workspace when the document
 * chat opens: the measurements panel gives way first, then the chat floats
 * over the page instead of squeezing the viewer.
 */
export const MIN_VIEWER_SHARE = 0.6;

export interface DockLayout {
  showLedger: boolean;
  floatChat: boolean;
}

export function dockLayout(opts: {
  workspace: number;
  ledger: number;
  chat: number;
  ledgerOpen: boolean;
  chatOpen: boolean;
}): DockLayout {
  const { workspace, ledger, chat, ledgerOpen, chatOpen } = opts;
  if (!chatOpen || workspace <= 0) return { showLedger: ledgerOpen, floatChat: false };
  const minViewer = workspace * MIN_VIEWER_SHARE;
  if (workspace - (ledgerOpen ? ledger : 0) - chat >= minViewer) return { showLedger: ledgerOpen, floatChat: false };
  if (workspace - chat >= minViewer) return { showLedger: false, floatChat: false };
  return { showLedger: ledgerOpen, floatChat: true };
}
