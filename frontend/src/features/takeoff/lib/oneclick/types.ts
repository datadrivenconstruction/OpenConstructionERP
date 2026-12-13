// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Contract of the one-click room / wall detector.
 *
 * Input is the flat segment soup of one PDF page in viewer units (1 pt at
 * scale 1, y down). `OneClickSheet` is structurally identical to the vector
 * layer's `VectorSheetData`, so a sheet extracted there is passed as is.
 */

/** Segment flag bits, same values as the vector layer. */
export const F_STROKE = 1;
export const F_FILL = 2;
export const F_CURVE = 4;

export interface OneClickSheet {
  width: number;
  height: number;
  /** x1,y1,x2,y2 per segment. */
  coords: Float32Array;
  flags: Uint8Array;
  /** Stroke width per segment in viewer units (0 for pure fills). */
  widths: Float32Array;
  count: number;
}

export interface Pt {
  x: number;
  y: number;
}

export interface OneClickOptions {
  /** Viewer units per metre (from the calibrated scale). Unknown = estimate from the walls. */
  unitsPerMetre?: number | null;
  /** Largest opening that is closed with a virtual edge, metres. Default 1.6. */
  maxGapM?: number;
  /** Close door openings. false = flood through them (suite / open plan). Default true. */
  closeGaps?: boolean;
  /** Smallest region that counts as a room, m2. Default 1.2. */
  minRoomAreaM2?: number;
  /** Subtract free-standing columns / cores from the room. Default true. */
  subtractIslands?: boolean;
}

export type GapKind = 'door' | 'collinear' | 'extension' | 'weld';

export interface ClosedGap {
  kind: GapKind;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  length: number;
}

export type IslandKind = 'column' | 'core' | 'other';

export interface Island {
  kind: IslandKind;
  polygon: Pt[];
  area: number;
  /** True when the island is removed from the room's net area. */
  subtracted: boolean;
}

/** Reason codes are rendered through i18n by the UI; params are plain numbers. */
export type ReasonCode =
  | 'walls_mode'
  | 'all_lines_mode'
  | 'closed_door'
  | 'closed_gap'
  | 'bridged_share'
  | 'column_subtracted'
  | 'island_ignored'
  | 'curved_wall'
  | 'hatch_ignored'
  | 'modes_agree'
  | 'modes_differ'
  | 'small_room'
  | 'scale_estimated'
  | 'clicked_wall'
  | 'ignored_small_enclosure';

export interface Reason {
  code: ReasonCode;
  /** +1 supports the boundary, -1 weakens it, 0 informational. */
  tone: 1 | 0 | -1;
  params?: Record<string, number>;
}

export interface RoomProposal {
  kind: 'room';
  /** Outer boundary, no repeated first point. */
  outer: Pt[];
  /** Subtracted holes (columns, cores). */
  holes: Pt[][];
  /** Net area in viewer units squared. */
  area: number;
  perimeter: number;
  /** 0..1, honest: backs the band in the review UI. */
  confidence: number;
  mode: 'walls' | 'all';
  gaps: ClosedGap[];
  islands: Island[];
  reasons: Reason[];
  /** Share of the boundary length that is real linework (1 = no virtual edges). */
  drawnShare: number;
  /** Hatch family covering most of the room interior, if any. */
  floorHatch: HatchFamily | null;
  /** Stable key for cache and de-duplication. */
  key: string;
}

export interface WallProposal {
  kind: 'wall';
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  length: number;
  /** Thickness in viewer units. */
  thickness: number;
  confidence: number;
  /** Hatch family inside the wall body, if any. */
  hatch: HatchFamily | null;
}

export type MaterialHint =
  | 'masonry'
  | 'concrete'
  | 'insulation'
  | 'timber'
  | 'tile'
  | 'metal'
  | 'earth'
  | 'unknown';

export interface HatchFamily {
  /** Stable id such as `d45-s3.0`. */
  id: string;
  /** Line directions in degrees, 0..180, one entry per family (cross hatch has two). */
  angles: number[];
  /** Spacing between lines in viewer units. */
  spacing: number;
  /** Segments that make the pattern. */
  count: number;
  bbox: [number, number, number, number];
  /** Pattern family name: stable vocabulary for tagging. */
  pattern: 'diagonal' | 'diagonal-reverse' | 'cross' | 'horizontal' | 'vertical' | 'grid' | 'solid';
  /** Suggested material; a convention, never a fact. */
  material: MaterialHint;
  confidence: number;
}

export interface WallRun {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  length: number;
  thickness: number;
  /** Source of the thickness: two parallel lines or one heavy stroke. */
  source: 'pair' | 'stroke';
  hatch: HatchFamily | null;
}

export interface DoorSwing {
  /** Hinge point. */
  x: number;
  y: number;
  radius: number;
  /** Closed-position leaf tip, the other jamb. */
  tipX: number;
  tipY: number;
}

export interface SheetAnalysis {
  /** Wall thickness estimate, viewer units (0 = no wall pairs found). */
  thickness: number;
  /** Viewer units per metre actually used (given or estimated). */
  unitsPerMetre: number;
  scaleEstimated: boolean;
  walls: WallRun[];
  doors: DoorSwing[];
  hatches: HatchFamily[];
  /** Number of segments dropped as hatch / stairs / glyph noise. */
  droppedSegments: number;
  wallShare: number;
}

export type FailReason =
  | 'not_enclosed'
  | 'outside_sheet_frame'
  | 'too_small'
  | 'no_linework'
  | 'is_wall';

export interface FailureDiagnostics {
  reason: FailReason;
  /** Open ends near the click that stop the region from closing, nearest first. */
  openEnds: Pt[];
  /** Set when the click was on a wall. */
  wall?: WallProposal;
}
