// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction

interface MeasuredItem {
  page: number;
  type: string;
  linkedPositionId?: string;
}

const ANNOTATION_TYPES = new Set(['cloud', 'arrow', 'text', 'rectangle', 'highlight']);

/** What the PDF takeoff shows right now, for the global chat: page, scale and measurement counts. */
export function pdfChatState(opts: {
  page: number;
  pageCount: number;
  measurements: readonly MeasuredItem[];
  isCalibrated: boolean;
  unit: string;
}): Record<string, unknown> {
  const measured = opts.measurements.filter((m) => !ANNOTATION_TYPES.has(m.type));
  const onPage = measured.filter((m) => m.page === opts.page);
  return {
    page: opts.page,
    page_count: opts.pageCount,
    calibrated: opts.isCalibrated,
    unit: opts.unit,
    measurements_total: measured.length,
    measurements_on_page: onPage.length,
    measurements_linked_to_boq: measured.filter((m) => Boolean(m.linkedPositionId)).length,
    measurement_types_on_page: [...new Set(onPage.map((m) => m.type))],
  };
}
