// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Public surface of sheet OCR for the takeoff viewer and the features that read sheet text. */
export { OcrReadAction } from './OcrReadAction';
export { OcrStatusChip } from './OcrStatusChip';
export { useSheetOcr, readerLangs } from './useSheetOcr';
export { ocrPageStore, useOcrStoreVersion, getOcrTextItems, ocrDocKeyFor, searchItemsForPage } from './pageStore';
export { pdfPageSource, OCR_DPI } from './pdfPageSource';
export { sheetOcr } from '../lib/ocr/client';
export { ocrWords, ocrText, ocrPageToTextItems, ocrMatchesForPage, findInOcrPage } from '../lib/ocr/text-api';
export { preprocessScan, estimateSkew } from '../lib/ocr/preprocess';
export type { OcrPage, OcrLine, OcrWord, OcrProgress, RasterSource } from '../lib/ocr/types';
export { findPagesWithoutText } from './scanDetect';
