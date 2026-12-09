// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/// <reference lib="webworker" />
import { OneClickEngine } from './engine';
import type { OneClickWorkerReply, OneClickWorkerRequest } from './client';

const ctx = self as unknown as DedicatedWorkerGlobalScope;
let eng: OneClickEngine | null = null;

ctx.onmessage = (ev: MessageEvent<OneClickWorkerRequest>) => {
  const q = ev.data;
  try {
    const out: OneClickWorkerReply = { id: q.id, ok: true };
    if (q.op === 'init') {
      eng = new OneClickEngine(q.sheet!, q.opts ?? {});
      out.analysis = eng.analysis;
    } else if (!eng) {
      throw new Error('not initialised');
    } else if (q.op === 'room') out.room = eng.roomAt(q.x!, q.y!, q.over);
    else if (q.op === 'all') out.rooms = eng.allRooms(q.over);
    else if (q.op === 'walls') out.walls = eng.walls();
    else if (q.op === 'wallAt') out.wall = eng.wallAt(q.x!, q.y!);
    ctx.postMessage(out);
  } catch (e) {
    ctx.postMessage({ id: q.id, ok: false, error: e instanceof Error ? e.message : String(e) } satisfies OneClickWorkerReply);
  }
};
