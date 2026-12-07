// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/// <reference lib="webworker" />
import { extractSegments } from './extract';
import { buildIndex } from './index';
import type { VectorWorkerReply, VectorWorkerRequest } from './sheet';

const ctx = self as unknown as DedicatedWorkerGlobalScope;

ctx.onmessage = (ev: MessageEvent<VectorWorkerRequest>) => {
  const q = ev.data;
  try {
    const seg = extractSegments(q.fnArray, q.argsArray, q.viewTransform, q.opts);
    // Tight copies so the transferred buffers carry no spare capacity.
    const coords = seg.coords.slice();
    const flags = seg.flags.slice();
    const widths = seg.widths.slice();
    const idx = buildIndex(coords, seg.count);
    const { coords: _c, ...index } = idx;
    void _c;
    const reply: VectorWorkerReply = {
      id: q.id,
      ok: true,
      sheet: { width: q.width, height: q.height, coords, flags, widths, count: seg.count, truncated: seg.truncated },
      index,
    };
    ctx.postMessage(reply, [
      coords.buffer, flags.buffer, widths.buffer,
      index.cellStart.buffer, index.cellItems.buffer, index.longs.buffer,
    ] as Transferable[]);
  } catch (e) {
    ctx.postMessage({ id: q.id, ok: false, error: e instanceof Error ? e.message : String(e) } satisfies VectorWorkerReply);
  }
};
