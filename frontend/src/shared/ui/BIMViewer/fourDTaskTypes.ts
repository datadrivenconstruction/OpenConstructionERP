/**
 * fourDTaskTypes — how each kind of work changes an element's look in 4D.
 *
 * An activity's task type picks an appearance profile; the profile says, for
 * the three stages an element goes through (before the work, during it,
 * after it), whether the element is drawn, in which colour and how opaque.
 * Pure data and lookups, free of React and Three.js.
 */

export const TASK_TYPES = ['construct', 'demolish', 'temporary', 'install', 'maintain'] as const;
export type TaskType = (typeof TASK_TYPES)[number];

export const DEFAULT_TASK_TYPE: TaskType = 'construct';

export function normalizeTaskType(value: unknown): TaskType {
  const text = typeof value === 'string' ? value.trim().toLowerCase() : '';
  return (TASK_TYPES as readonly string[]).includes(text) ? (text as TaskType) : DEFAULT_TASK_TYPE;
}

/** Row code of a task type in `FourDTimeIndex.types` and in the look table. */
export function taskTypeCode(type: TaskType): number {
  return TASK_TYPES.indexOf(type);
}

export const LOOK_STAGES = ['not_started', 'in_progress', 'completed'] as const;
export type LookStage = (typeof LOOK_STAGES)[number];

/** `color: null` keeps the model's own colour. */
export interface FourDLook {
  visible: boolean;
  color: string | null;
  opacity: number;
}

export type FourDAppearance = Record<TaskType, Record<LookStage, FourDLook>>;

const GHOST: FourDLook = { visible: true, color: '#9ca3af', opacity: 0.2 };
const NORMAL: FourDLook = { visible: true, color: null, opacity: 1 };
const GONE: FourDLook = { visible: false, color: null, opacity: 1 };

export const DEFAULT_APPEARANCE: FourDAppearance = {
  // Transparent ghost, amber while built, then the model's own colour.
  construct: { not_started: GHOST, in_progress: { visible: true, color: '#f59e0b', opacity: 1 }, completed: NORMAL },
  // Stands as built, turns red while torn down, then disappears.
  demolish: { not_started: NORMAL, in_progress: { visible: true, color: '#ef4444', opacity: 0.7 }, completed: GONE },
  // Appears for the works and disappears again, yellow throughout.
  temporary: { not_started: GONE, in_progress: { visible: true, color: '#facc15', opacity: 1 }, completed: GONE },
  install: { not_started: GHOST, in_progress: { visible: true, color: '#3b82f6', opacity: 1 }, completed: NORMAL },
  maintain: { not_started: NORMAL, in_progress: { visible: true, color: '#14b8a6', opacity: 1 }, completed: NORMAL },
};

const HEX = /^#[0-9a-f]{6}$/i;

function cleanLook(raw: unknown, fallback: FourDLook): FourDLook {
  if (!raw || typeof raw !== 'object') return fallback;
  const r = raw as Record<string, unknown>;
  const opacity = typeof r.opacity === 'number' && Number.isFinite(r.opacity) ? r.opacity : fallback.opacity;
  return {
    visible: typeof r.visible === 'boolean' ? r.visible : fallback.visible,
    color: r.color === null ? null : typeof r.color === 'string' && HEX.test(r.color) ? r.color : fallback.color,
    opacity: Math.min(1, Math.max(0, opacity)),
  };
}

/** Defaults overlaid with whatever a person saved; unknown or broken parts fall back. */
export function mergeAppearance(stored: unknown): FourDAppearance {
  const src = stored && typeof stored === 'object' ? (stored as Record<string, Record<string, unknown>>) : {};
  const out = {} as FourDAppearance;
  for (const type of TASK_TYPES) {
    const row = {} as Record<LookStage, FourDLook>;
    for (const stage of LOOK_STAGES) row[stage] = cleanLook(src[type]?.[stage], DEFAULT_APPEARANCE[type][stage]);
    out[type] = row;
  }
  return out;
}

/**
 * Look per (task type, status code), indexed `typeCode * 4 + statusCode`.
 * Status codes follow the time index (0 unlinked, 1 not started, 2 in
 * progress, 3 completed); unlinked elements have no look and stay untouched.
 */
export function lookTable(appearance: FourDAppearance): ReadonlyArray<FourDLook | null> {
  const table: Array<FourDLook | null> = [];
  for (const type of TASK_TYPES) {
    const a = appearance[type];
    table.push(null, a.not_started, a.in_progress, a.completed);
  }
  return table;
}
