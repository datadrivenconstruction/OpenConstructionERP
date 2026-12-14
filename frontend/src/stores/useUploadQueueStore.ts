// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Global upload/processing queue store.
 *
 * Persists across page navigation — upload or CAD conversion continues
 * in background even when user navigates to other modules.
 */

import { create } from 'zustand';

export type TaskStatus = 'queued' | 'processing' | 'completed' | 'error';
export type TaskType = 'cad_convert' | 'file_upload' | 'import';

/** Where a tracked upload is: sending bytes, or waiting for the server to work on them. */
export type TaskPhase = 'uploading' | 'processing';

export interface QueueTask {
  id: string;
  type: TaskType;
  filename: string;
  status: TaskStatus;
  progress: number;       // 0-100
  message?: string;
  error?: string;
  resultSessionId?: string;  // for CAD conversions
  resultUrl?: string;        // for navigating to result
  startedAt: number;
  completedAt?: number;
  /** Set by tracked uploads; the shared progress card renders from these fields. */
  phase?: TaskPhase;
  bytesLoaded?: number;
  bytesTotal?: number;
  speedBps?: number | null;
  etaS?: number | null;
  /** Named server stage while `phase` is processing. */
  stage?: string;
  /** When the server began working (ms since epoch), for the elapsed line. */
  processingStartedAt?: number;
  /** `type:name:size`, so the same file cannot be queued twice while one is active. */
  fingerprint?: string;
  /** Set while an automatic resend is waiting after a network error or an overloaded server. */
  retrying?: { attempt: number; max: number; reason: 'network' | 'busy' };
  cancel?: () => void;
  retry?: () => void;
}

interface UploadQueueState {
  tasks: QueueTask[];
  addTask: (task: Omit<QueueTask, 'startedAt'>) => void;
  updateTask: (id: string, updates: Partial<QueueTask>) => void;
  removeTask: (id: string) => void;
  clearCompleted: () => void;
  activeCount: () => number;
  findActive: (fingerprint: string) => QueueTask | undefined;
}

export const useUploadQueueStore = create<UploadQueueState>((set, get) => ({
  tasks: [],

  addTask: (task) =>
    set((state) => ({
      tasks: [{ ...task, startedAt: Date.now() }, ...state.tasks],
    })),

  updateTask: (id, updates) =>
    set((state) => ({
      tasks: state.tasks.map((t) => (t.id === id ? { ...t, ...updates } : t)),
    })),

  removeTask: (id) =>
    set((state) => ({
      tasks: state.tasks.filter((t) => t.id !== id),
    })),

  clearCompleted: () =>
    set((state) => ({
      tasks: state.tasks.filter((t) => t.status !== 'completed' && t.status !== 'error'),
    })),

  activeCount: () => get().tasks.filter((t) => t.status === 'processing' || t.status === 'queued').length,

  findActive: (fingerprint) =>
    get().tasks.find((t) => t.fingerprint === fingerprint && (t.status === 'processing' || t.status === 'queued')),
}));
