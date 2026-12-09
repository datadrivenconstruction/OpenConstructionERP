// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * `OcrBackend` over onnxruntime. The runtime module is injected, so the same code runs in the browser
 * worker (onnxruntime-web, WASM) and in tests (the same package under Node).
 */

import { charsPinFor, recPinFor } from './models';
import type { OcrBackend } from './pipeline';

/** The slice of the onnxruntime API used here. */
export interface OrtLike {
  InferenceSession: {
    create(model: Uint8Array, options?: Record<string, unknown>): Promise<OrtSession>;
  };
  Tensor: new (type: 'float32', data: Float32Array, dims: number[]) => unknown;
}

export interface OrtSession {
  inputNames: readonly string[];
  outputNames: readonly string[];
  run(feeds: Record<string, unknown>): Promise<Record<string, { data: Float32Array | ArrayLike<number>; dims: readonly number[] }>>;
  release?(): Promise<void>;
}

/** Fetches (and verifies) the bytes of a pinned model file. */
export type ModelLoader = (file: string) => Promise<Uint8Array>;

export interface OrtBackend extends OcrBackend {
  /** Make sure the models for these scripts are loaded (detection and orientation always). */
  prepare(scripts: readonly string[]): Promise<void>;
  dispose(): Promise<void>;
}

const MAX_REC_SESSIONS = 2;

export function createOrtBackend(ort: OrtLike, load: ModelLoader, sessionOptions: Record<string, unknown> = {}): OrtBackend {
  const options = { executionProviders: ['wasm'], graphOptimizationLevel: 'all', ...sessionOptions };
  let det: OrtSession | null = null;
  let cls: OrtSession | null = null;
  const rec = new Map<string, OrtSession>();
  const chars = new Map<string, string[]>();

  const open = async (file: string) => ort.InferenceSession.create(await load(file), options);

  const ensureRec = async (script: string): Promise<OrtSession> => {
    const have = rec.get(script);
    if (have) {
      // refresh LRU order
      rec.delete(script);
      rec.set(script, have);
      return have;
    }
    const session = await open(recPinFor(script).file);
    if (!chars.has(script)) {
      const raw = await load(charsPinFor(script).file);
      chars.set(script, JSON.parse(new TextDecoder().decode(raw)) as string[]);
    }
    rec.set(script, session);
    while (rec.size > MAX_REC_SESSIONS) {
      const oldest = rec.keys().next().value as string;
      const s = rec.get(oldest);
      rec.delete(oldest);
      await s?.release?.();
    }
    return session;
  };

  const first = (out: Record<string, { data: Float32Array | ArrayLike<number>; dims: readonly number[] }>) => out[Object.keys(out)[0]!]!;

  return {
    async prepare(scripts) {
      det ??= await open('det_ppocrv5_mobile.onnx');
      cls ??= await open('cls_ppocrv5_mobile.onnx');
      for (const s of scripts) {
        await ensureRec(s);
        if (!chars.has(s)) {
          chars.set(s, JSON.parse(new TextDecoder().decode(await load(charsPinFor(s).file))) as string[]);
        }
      }
    },
    async det(input, w, h) {
      det ??= await open('det_ppocrv5_mobile.onnx');
      const out = await det.run({ [det.inputNames[0]!]: new ort.Tensor('float32', input, [1, 3, h, w]) });
      return first(out).data as Float32Array;
    },
    async cls(input, n) {
      cls ??= await open('cls_ppocrv5_mobile.onnx');
      const out = await cls.run({ [cls.inputNames[0]!]: new ort.Tensor('float32', input, [n, 3, 80, 160]) });
      return first(out).data as Float32Array;
    },
    async rec(script, input, n, width) {
      const session = await ensureRec(script);
      const out = first(await session.run({ [session.inputNames[0]!]: new ort.Tensor('float32', input, [n, 3, 48, width]) }));
      const dims = out.dims;
      return { data: out.data as Float32Array, steps: dims[1]!, classes: dims[2]! };
    },
    chars(script) {
      const c = chars.get(script);
      if (!c) throw new Error(`character list for ${script} is not loaded`);
      return c;
    },
    async dispose() {
      await det?.release?.();
      await cls?.release?.();
      for (const s of rec.values()) await s.release?.();
      det = cls = null;
      rec.clear();
    },
  };
}
