// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Messages between the main thread and the OCR worker. */

import type { OcrOptions, OcrPage, OcrProgress } from './types';

export type SerialOptions = Omit<OcrOptions, 'signal' | 'onProgress'>;

export type ToWorker =
  | { t: 'read'; id: number; width: number; height: number; options: SerialOptions }
  | { t: 'prepare'; id: number; langs: string[] }
  | { t: 'abort'; id: number }
  | { t: 'source-result'; reqId: number; data: Uint8Array }
  | { t: 'source-error'; reqId: number; message: string }
  | { t: 'dispose' };

export type FromWorker =
  | { t: 'progress'; id: number; p: OcrProgress }
  | { t: 'source-req'; id: number; reqId: number; x: number; y: number; w: number; h: number; outW: number; outH: number; mode: 'gray' | 'rgb' }
  | { t: 'done'; id: number; page: OcrPage }
  | { t: 'prepared'; id: number }
  | { t: 'error'; id: number; name: string; message: string };
