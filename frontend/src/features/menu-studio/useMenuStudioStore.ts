// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// UI state of the Menu Studio dialog: every entry point (sidebar footer,
// profile menu, Settings > Company > Menu, the admin banner) opens the same one.

import { create } from 'zustand';

export type StudioScope = 'company' | 'mine';

interface MenuStudioState {
  open: boolean;
  scope: StudioScope;
  /** Bumped when "Edit rows in the sidebar" is asked for; the sidebar enters its editor. */
  sidebarEditRequest: number;
  openStudio: (scope?: StudioScope) => void;
  close: () => void;
  requestSidebarEdit: () => void;
}

export const useMenuStudioStore = create<MenuStudioState>((set) => ({
  open: false,
  scope: 'company',
  sidebarEditRequest: 0,
  openStudio: (scope = 'company') => set({ open: true, scope }),
  close: () => set({ open: false }),
  requestSidebarEdit: () => set((s) => ({ open: false, sidebarEditRequest: s.sidebarEditRequest + 1 })),
}));
