/**
 * A one-page vector plan, built in memory so the E2E needs no binary fixture.
 *
 * The sheet is 36 x 24 in (2592 x 1728 pt) at 1/4" = 1'-0", so one foot is 18 pt.
 * The driveway outline is 360 x 270 pt = 20 ft x 15 ft = 300 sq ft, and the sheet
 * says so in its own text ("300 SF"), the way a drawn plan states an area.
 */
export const SHEET = { width: 2592, height: 1728 };
export const PT_PER_FOOT = 18;
export const DRIVEWAY_PT = { x: 600, y: 600, w: 360, h: 270 };
export const DRIVEWAY_SQFT = (DRIVEWAY_PT.w / PT_PER_FOOT) * (DRIVEWAY_PT.h / PT_PER_FOOT);
export const SQ_FT_IN_SQ_M = 0.3048 * 0.3048;
/** Points per metre of a 1/4" = 1'-0" sheet, as the takeoff scale math derives it. */
export const PPU_QUARTER_INCH = PT_PER_FOOT / 0.3048;

export function buildPlanPdf(): Buffer {
  const { x, y, w, h } = DRIVEWAY_PT;
  const content = [
    '1 w',
    `${x} ${y} ${w} ${h} re S`,
    'BT /F1 14 Tf 620 740 Td (DRIVEWAY 300 SF) Tj ET',
    "BT /F1 12 Tf 80 80 Td (SCALE: 1/4\" = 1'-0\") Tj ET",
  ].join('\n');
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${SHEET.width} ${SHEET.height}] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>`,
    `<< /Length ${Buffer.byteLength(content, 'latin1')} >>\nstream\n${content}\nendstream`,
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
  ];
  let out = '%PDF-1.4\n';
  const offsets: number[] = [];
  objects.forEach((body, i) => {
    offsets.push(Buffer.byteLength(out, 'latin1'));
    out += `${i + 1} 0 obj\n${body}\nendobj\n`;
  });
  const xref = Buffer.byteLength(out, 'latin1');
  out += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  for (const off of offsets) out += `${String(off).padStart(10, '0')} 00000 n \n`;
  out += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(out, 'latin1');
}
