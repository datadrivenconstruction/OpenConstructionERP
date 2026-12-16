// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Public data model of the sheet OCR. Other takeoff features (scale detection,
 * schedules, text search) read `OcrPage`; nothing outside this folder needs to
 * know which engine produced it.
 *
 * Coordinates are in the pixel space of the raster the engine was given
 * (origin top-left, y down). `pxPerUnit` on the page converts to the overlay's
 * PDF-unit space (`pageUnitsToPx` / `ocrPageToTextItems` in `text-api.ts`).
 */

export interface Pt {
  x: number;
  y: number;
}

/** Oriented text box: centre, size along / across the reading direction, and the angle of the reading
 *  direction in radians (0 = left-to-right, positive = clockwise on screen, y down). */
export interface OrientedBox {
  cx: number;
  cy: number;
  /** Extent along the reading direction. */
  w: number;
  /** Extent across it. */
  h: number;
  angle: number;
}

/** One recognised text line (a detected text region read as one string). */
export interface OcrLine {
  text: string;
  /** Mean per-character confidence, 0..1. */
  conf: number;
  box: OrientedBox;
  /** Axis-aligned envelope of `box`: [minX, minY, maxX, maxY]. */
  bbox: [number, number, number, number];
  /** Recognition script that produced the text (`latin`, `cyrillic`, ...). */
  script: string;
  /** Per character of `text` (UTF-16 code unit index), start/end as a 0..1 fraction of the line length,
   *  so a sub-string can be boxed without re-running recognition. Same length as `text`. */
  spans: Array<[number, number]>;
}

/** A whitespace-delimited token of a line with its own box. */
export interface OcrWord {
  text: string;
  conf: number;
  bbox: [number, number, number, number];
  /** Index of the line it came from in `OcrPage.lines`. */
  line: number;
}

export type OcrEngineKind = 'device' | 'server';

export interface OcrPage {
  /** Raster size the coordinates refer to. */
  width: number;
  height: number;
  /** Raster pixels per PDF user unit the page was read at (e.g. 200 / 72 for a 200 dpi read). */
  pxPerUnit: number;
  lines: OcrLine[];
  engine: OcrEngineKind;
  /** Scripts the recognisers covered, in the order they were tried. */
  scripts: string[];
  /** Wall time of the read in milliseconds. */
  ms: number;
  /** Estimated rotation of the page content from the text lines, degrees, clockwise-positive; null when
   *  there were too few lines to say. */
  skewDeg: number | null;
  /** Set when the read was cut short or reduced (`pixel-cap`, `tile-cap`, `aborted`). */
  limits: OcrLimit[];
}

export type OcrLimit = 'pixel-cap' | 'tile-cap' | 'line-cap';

export interface OcrProgress {
  phase: 'models' | 'detect' | 'recognize' | 'done';
  /** 0..1 across the whole job. */
  fraction: number;
  /** Model download progress, bytes, while `phase === 'models'`. */
  loadedBytes?: number;
  totalBytes?: number;
  /** Lines read so far. */
  lines?: number;
}

/** A source of raster pixels that never has to exist as one big bitmap. */
export interface RasterSource {
  width: number;
  height: number;
  /** Grey (0..255, 0 = black) or RGB bytes of the rectangle `(x, y, w, h)`, resampled to `outW x outH`.
   *  `rgb` returns interleaved RGB. */
  read(x: number, y: number, w: number, h: number, outW: number, outH: number, mode: 'gray' | 'rgb'): Promise<Uint8Array> | Uint8Array;
}

export interface OcrOptions {
  /** Language codes (BCP-47 primary subtags, e.g. `en`, `de`, `ru`, `ar`, `zh`). Default `['en']`. */
  langs?: string[];
  /** Upper bound for pixels read (width x height); larger sources are read at a reduced scale. */
  maxPixels?: number;
  /** Upper bound for detection tiles. */
  maxTiles?: number;
  /** Upper bound for recognised lines per page. */
  maxLines?: number;
  /** Run detection on the sheet scaled by this factor (0.25..1, default 1). Text is still read at full
   *  resolution; lower values are several times faster and suit text taller than ~24 px. */
  detScale?: number;
  /** Minimum recognition confidence kept (0..1). */
  minConf?: number;
  signal?: AbortSignal;
  onProgress?: (p: OcrProgress) => void;
}
