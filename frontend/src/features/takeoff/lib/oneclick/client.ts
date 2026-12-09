// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Async facade over the one-click engine. The engine lives in a worker so a
 * hover never blocks the viewer; without Worker support (tests, old shells)
 * the same API runs the engine in the calling thread.
 */

import { OneClickEngine, type RoomResult } from './engine';
import type { OneClickOptions, OneClickSheet, RoomProposal, SheetAnalysis, WallProposal } from './types';

export interface OneClickWorkerRequest {
  id: number;
  op: 'init' | 'room' | 'all' | 'walls' | 'wallAt';
  sheet?: OneClickSheet;
  opts?: OneClickOptions;
  x?: number;
  y?: number;
  over?: Partial<OneClickOptions>;
}

export interface OneClickWorkerReply {
  id: number;
  ok: boolean;
  error?: string;
  analysis?: SheetAnalysis;
  room?: RoomResult;
  rooms?: RoomProposal[];
  walls?: WallProposal[];
  wall?: WallProposal | null;
}

export interface OneClickApi {
  readonly analysis: SheetAnalysis;
  roomAt(x: number, y: number, over?: Partial<OneClickOptions>): Promise<RoomResult>;
  allRooms(over?: Partial<OneClickOptions>): Promise<RoomProposal[]>;
  walls(): Promise<WallProposal[]>;
  wallAt(x: number, y: number): Promise<WallProposal | null>;
  dispose(): void;
}

class LocalClient implements OneClickApi {
  private readonly eng: OneClickEngine;
  constructor(sheet: OneClickSheet, opts: OneClickOptions) {
    this.eng = new OneClickEngine(sheet, opts);
  }
  get analysis(): SheetAnalysis {
    return this.eng.analysis;
  }
  roomAt(x: number, y: number, over?: Partial<OneClickOptions>): Promise<RoomResult> {
    return Promise.resolve(this.eng.roomAt(x, y, over));
  }
  allRooms(over?: Partial<OneClickOptions>): Promise<RoomProposal[]> {
    return Promise.resolve(this.eng.allRooms(over));
  }
  walls(): Promise<WallProposal[]> {
    return Promise.resolve(this.eng.walls());
  }
  wallAt(x: number, y: number): Promise<WallProposal | null> {
    return Promise.resolve(this.eng.wallAt(x, y));
  }
  dispose(): void {}
}

class WorkerClient implements OneClickApi {
  private seq = 0;
  private readonly pending = new Map<number, { resolve: (r: OneClickWorkerReply) => void; reject: (e: Error) => void }>();
  analysis!: SheetAnalysis;

  private constructor(private readonly worker: Worker) {
    worker.onmessage = (ev: MessageEvent<OneClickWorkerReply>) => {
      const p = this.pending.get(ev.data.id);
      if (!p) return;
      this.pending.delete(ev.data.id);
      if (ev.data.ok) p.resolve(ev.data);
      else p.reject(new Error(ev.data.error ?? 'one-click worker failed'));
    };
    worker.onerror = () => {
      for (const p of this.pending.values()) p.reject(new Error('one-click worker crashed'));
      this.pending.clear();
    };
  }

  static async create(sheet: OneClickSheet, opts: OneClickOptions): Promise<WorkerClient> {
    const worker = new Worker(new URL('./oneclick.worker.ts', import.meta.url), { type: 'module' });
    const c = new WorkerClient(worker);
    const r = await c.call({ op: 'init', sheet, opts });
    c.analysis = r.analysis!;
    return c;
  }

  private call(req: Omit<OneClickWorkerRequest, 'id'>): Promise<OneClickWorkerReply> {
    const id = ++this.seq;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.worker.postMessage({ ...req, id } satisfies OneClickWorkerRequest);
    });
  }

  async roomAt(x: number, y: number, over?: Partial<OneClickOptions>): Promise<RoomResult> {
    return (await this.call({ op: 'room', x, y, over })).room!;
  }
  async allRooms(over?: Partial<OneClickOptions>): Promise<RoomProposal[]> {
    return (await this.call({ op: 'all', over })).rooms!;
  }
  async walls(): Promise<WallProposal[]> {
    return (await this.call({ op: 'walls' })).walls!;
  }
  async wallAt(x: number, y: number): Promise<WallProposal | null> {
    return (await this.call({ op: 'wallAt', x, y })).wall ?? null;
  }
  dispose(): void {
    for (const p of this.pending.values()) p.reject(new Error('disposed'));
    this.pending.clear();
    this.worker.terminate();
  }
}

/** The sheet is copied into the worker (the caller keeps its buffers for snapping). */
export async function createOneClick(sheet: OneClickSheet, opts: OneClickOptions = {}): Promise<OneClickApi> {
  if (typeof Worker !== 'undefined') {
    try {
      const s: OneClickSheet = {
        width: sheet.width, height: sheet.height, count: sheet.count,
        coords: sheet.coords.slice(0, sheet.count * 4), flags: sheet.flags.slice(0, sheet.count),
        widths: sheet.widths.slice(0, sheet.count),
      };
      return await WorkerClient.create(s, opts);
    } catch {
      /* fall through to the in-thread engine */
    }
  }
  return new LocalClient(sheet, opts);
}
