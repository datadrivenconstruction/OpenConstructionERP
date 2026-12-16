import { create } from 'zustand';

export type CommunityTab = 'ideas' | 'questions' | 'shipped';

interface CommunityDrawerStore {
  open: boolean;
  tab: CommunityTab;
  show: (tab?: CommunityTab) => void;
  close: () => void;
  setTab: (tab: CommunityTab) => void;
}

/** One drawer for the whole app; the help menu and the sidebar row open it. */
export const useCommunityDrawer = create<CommunityDrawerStore>((set) => ({
  open: false,
  tab: 'ideas',
  show: (tab) => set((s) => ({ open: true, tab: tab ?? s.tab })),
  close: () => set({ open: false }),
  setTab: (tab) => set({ tab }),
}));
