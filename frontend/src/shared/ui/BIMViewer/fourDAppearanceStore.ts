import { useSyncExternalStore } from 'react';
import { DEFAULT_APPEARANCE, mergeAppearance, type FourDAppearance, type FourDLook, type LookStage, type TaskType } from './fourDTaskTypes';

const STORAGE_KEY = 'oe.4d.appearance';

function load(): FourDAppearance {
  try {
    const raw = typeof localStorage === 'undefined' ? null : localStorage.getItem(STORAGE_KEY);
    return mergeAppearance(raw ? JSON.parse(raw) : null);
  } catch {
    return mergeAppearance(null);
  }
}

let current: FourDAppearance = load();
const listeners = new Set<() => void>();

function commit(next: FourDAppearance): void {
  current = next;
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch {
    // Private mode or full storage: the choice still applies for this session.
  }
  listeners.forEach((l) => l());
}

export function getFourDAppearance(): FourDAppearance {
  return current;
}

export function setFourDLook(type: TaskType, stage: LookStage, patch: Partial<FourDLook>): void {
  commit(mergeAppearance({ ...current, [type]: { ...current[type], [stage]: { ...current[type][stage], ...patch } } }));
}

export function resetFourDAppearance(): void {
  commit(mergeAppearance(DEFAULT_APPEARANCE));
}

export function useFourDAppearance(): FourDAppearance {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    getFourDAppearance,
    getFourDAppearance,
  );
}
