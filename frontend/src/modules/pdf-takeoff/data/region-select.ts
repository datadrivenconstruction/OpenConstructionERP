// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Chat area selection on a PDF page: client-px gesture points to page points
 * (the space measurements are stored in) and what lies inside the region.
 */
import { bboxOf, outlineOf, pointInPolygon, polygonArea, type RegionMode } from '@/features/erp-chat/DocumentChat/useChatRegionStore';
import { pagePointFromClient, type ClientRectLike, type PagePoint } from './pointer-map';

/** Map client-px gesture points onto the page. Independent of devicePixelRatio: only the rect and the zoom matter. */
export function clientPolygonToPage(points: { x: number; y: number }[], rect: ClientRectLike, zoom: number): PagePoint[] {
  return points.map((p) => pagePointFromClient({ clientX: p.x, clientY: p.y }, rect, zoom));
}

export interface PdfRegionShape {
  bbox: [number, number, number, number];
  outline: PagePoint[];
  /** Area in page points squared. */
  area: number;
}

/** Outline, bbox and area of a finished gesture, in page points. */
export function pdfRegionShape(pagePoints: PagePoint[], mode: RegionMode): PdfRegionShape {
  const outline = outlineOf(pagePoints, mode);
  return { bbox: bboxOf(outline), outline, area: polygonArea(outline) };
}

/** Measurements of one page with at least one point inside the region. */
export function countMeasurementsInRegion(
  measurements: { page: number; points: PagePoint[] }[],
  page: number,
  outline: PagePoint[],
): number {
  return measurements.filter((m) => m.page === page && m.points.some((p) => pointInPolygon(p, outline))).length;
}

/** Real area in m2 from page points squared and the page's pixels per metre; null when the page is not calibrated. */
export function regionAreaM2(areaPt: number, pixelsPerUnit: number): number | null {
  return pixelsPerUnit > 0 ? areaPt / (pixelsPerUnit * pixelsPerUnit) : null;
}
