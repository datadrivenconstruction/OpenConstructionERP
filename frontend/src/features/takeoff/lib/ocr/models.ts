// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The pinned OCR model bundle and the language -> recogniser routing.
 *
 * Models: PP-OCRv5 mobile text detection, textline orientation and per-script recognition. Weights by the
 * PaddleOCR authors (Apache-2.0), ONNX export by the RapidOCR project (Apache-2.0, release v3.10.0).
 * Runtime: onnxruntime-web (MIT).
 *
 * Every file is pinned by sha256 and size here AND in `backend/app/modules/takeoff/ocr_models.json`; a test
 * keeps the two identical. The browser verifies each download against this table before building a session,
 * so a tampered host cannot feed it a different network.
 */

export type ModelKind = 'det' | 'cls' | 'rec' | 'chars';

export interface ModelPin {
  id: string;
  kind: ModelKind;
  file: string;
  sha256: string;
  size: number;
  script?: string;
  /** Recognition models: CTC output width = blank + characters + space. */
  classes?: number;
}

export const OCR_MODELS: readonly ModelPin[] = [
  { id: 'det_ppocrv5_mobile', kind: 'det', file: 'det_ppocrv5_mobile.onnx', sha256: '4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae', size: 4819576 },
  { id: 'cls_ppocrv5_mobile', kind: 'cls', file: 'cls_ppocrv5_mobile.onnx', sha256: '54379ae5174d026780215fc748a7f31910dee36818e63d49e17dc598ecc82df7', size: 1018508 },
  { id: 'rec_latin_ppocrv5_mobile', kind: 'rec', file: 'rec_latin_ppocrv5_mobile.onnx', sha256: 'b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a', size: 7904513, script: 'latin', classes: 504 },
  { id: 'rec_latin_ppocrv5_mobile_chars', kind: 'chars', file: 'rec_latin_ppocrv5_mobile.chars.json', sha256: 'eb8d3d9db5b40f0f22a6b69838ee483f0d980c8d559477d33ccdea03cf9a1189', size: 2645, script: 'latin' },
  { id: 'rec_eslav_ppocrv5_mobile', kind: 'rec', file: 'rec_eslav_ppocrv5_mobile.onnx', sha256: '08705d6721849b1347d26187f15a5e362c431963a2a62bfff4feac578c489aab', size: 7911802, script: 'eslav', classes: 519 },
  { id: 'rec_eslav_ppocrv5_mobile_chars', kind: 'chars', file: 'rec_eslav_ppocrv5_mobile.chars.json', sha256: '201d027c905c511cf056c85a9ad9e7c60eb04df2d588fe0058ace727202aa3be', size: 2704, script: 'eslav' },
  { id: 'rec_cyrillic_ppocrv5_mobile', kind: 'rec', file: 'rec_cyrillic_ppocrv5_mobile.onnx', sha256: '90f761b4bfcce0c8c561c0cb5c887b0971d3ec01c32164bdf7374a35b0982711', size: 8074092, script: 'cyrillic', classes: 852 },
  { id: 'rec_cyrillic_ppocrv5_mobile_chars', kind: 'chars', file: 'rec_cyrillic_ppocrv5_mobile.chars.json', sha256: 'd7d6c3af9c00e9c040635721238a58508ad4f1bc04ca39e1beaeb36c77d9fd1a', size: 4488, script: 'cyrillic' },
  { id: 'rec_arabic_ppocrv5_mobile', kind: 'rec', file: 'rec_arabic_ppocrv5_mobile.onnx', sha256: 'c1192e632d0baa9146ae5b756a0e635e3dc63c1733737ebfd1629e87144e9295', size: 8023828, script: 'arabic', classes: 749 },
  { id: 'rec_arabic_ppocrv5_mobile_chars', kind: 'chars', file: 'rec_arabic_ppocrv5_mobile.chars.json', sha256: 'fb8518cf20a1c2461f991c0bdd2c4a4283651fd87f1968ed9434cf12587d22d1', size: 3870, script: 'arabic' },
  { id: 'rec_ch_ppocrv5_mobile', kind: 'rec', file: 'rec_ch_ppocrv5_mobile.onnx', sha256: '5825fc7ebf84ae7a412be049820b4d86d77620f204a041697b0494669b1742c5', size: 16631306, script: 'ch', classes: 18385 },
  { id: 'rec_ch_ppocrv5_mobile_chars', kind: 'chars', file: 'rec_ch_ppocrv5_mobile.chars.json', sha256: '504ee9cb73814012578c05a0108249a68c6923abdc961534f557ac63c6ce58e3', size: 110785, script: 'ch' },
  { id: 'rec_korean_ppocrv5_mobile', kind: 'rec', file: 'rec_korean_ppocrv5_mobile.onnx', sha256: 'cd6e2ea50f6943ca7271eb8c56a877a5a90720b7047fe9c41a2e541a25773c9b', size: 13488748, script: 'korean', classes: 11947 },
  { id: 'rec_korean_ppocrv5_mobile_chars', kind: 'chars', file: 'rec_korean_ppocrv5_mobile.chars.json', sha256: '19202c63ebc100f1fd9a47befa29a9a00d21cfde77c9e82f6b21e02e8cfdacd8', size: 71348, script: 'korean' },
  { id: 'rec_th_ppocrv5_mobile', kind: 'rec', file: 'rec_th_ppocrv5_mobile.onnx', sha256: 'de541dd83161c241ff426f7ecfd602a0ba77d686cf3ab9a6c255ea82fd08006e', size: 7915294, script: 'th', classes: 526 },
  { id: 'rec_th_ppocrv5_mobile_chars', kind: 'chars', file: 'rec_th_ppocrv5_mobile.chars.json', sha256: '7fea4a8427034c7762f4854c76b6ba97dac773469e85d375b859f28d494a66d5', size: 2822, script: 'th' },
  { id: 'rec_el_ppocrv5_mobile', kind: 'rec', file: 'rec_el_ppocrv5_mobile.onnx', sha256: 'b4368bccd557123c702b7549fee6cd1e94b581337d1c9b65310f109131542b7f', size: 7832350, script: 'el', classes: 356 },
  { id: 'rec_el_ppocrv5_mobile_chars', kind: 'chars', file: 'rec_el_ppocrv5_mobile.chars.json', sha256: '811cd8e8e5aaef5ff35d058c60f79ea012dc64bf24263b2031a0a05381af2b57', size: 1817, script: 'el' },
  { id: 'rec_devanagari_ppocrv5_mobile', kind: 'rec', file: 'rec_devanagari_ppocrv5_mobile.onnx', sha256: 'd6f0a906580e3fa6b324a318718f1f31f268b6ea8ef985f91c2012a37f52c91e', size: 7940361, script: 'devanagari', classes: 570 },
  { id: 'rec_devanagari_ppocrv5_mobile_chars', kind: 'chars', file: 'rec_devanagari_ppocrv5_mobile.chars.json', sha256: '10ac6cb2c404e0f4afb2c8ffa809a59530f484e28beb00aa91c4ce4555298ab1', size: 3086, script: 'devanagari' },
  { id: 'rec_ta_ppocrv5_mobile', kind: 'rec', file: 'rec_ta_ppocrv5_mobile.onnx', sha256: 'a42448808b7dea87597336f12438935f40353f1949e8360acd9e06b4da21bfe1', size: 7909926, script: 'ta', classes: 515 },
  { id: 'rec_ta_ppocrv5_mobile_chars', kind: 'chars', file: 'rec_ta_ppocrv5_mobile.chars.json', sha256: '1fbc73ffdb6e545e75b00c5a1d36ed74bf776f370f8d67af2d7723e5eb060720', size: 2756, script: 'ta' },
  { id: 'rec_te_ppocrv5_mobile', kind: 'rec', file: 'rec_te_ppocrv5_mobile.onnx', sha256: 'a3690451b50028a09a3316a1274f7c05728151ea3f8fd392696397a7fefcbd92', size: 7923102, script: 'te', classes: 542 },
  { id: 'rec_te_ppocrv5_mobile_chars', kind: 'chars', file: 'rec_te_ppocrv5_mobile.chars.json', sha256: 'c83cde8dc3c365a9ae2e18bda12f9ee004a941d62bdede617258270cbfa528b7', size: 2918, script: 'te' },
];

/** Where the same-origin host serves the files. */
export const OCR_MODEL_BASE = '/api/v1/takeoff/ocr/models';

export function modelUrl(file: string): string {
  return `${OCR_MODEL_BASE}/${file}`;
}

export function modelByFile(file: string): ModelPin | undefined {
  return OCR_MODELS.find((m) => m.file === file);
}

export type OcrScript = 'latin' | 'eslav' | 'cyrillic' | 'arabic' | 'ch' | 'korean' | 'th' | 'el' | 'devanagari' | 'ta' | 'te';

/** Primary language subtag -> recognition script. Languages without an entry have no on-device recogniser
 *  (the caller falls back to the server). */
const LANG_SCRIPT: Record<string, OcrScript> = {
  // Latin script
  en: 'latin', de: 'latin', fr: 'latin', es: 'latin', pt: 'latin', it: 'latin', nl: 'latin', pl: 'latin',
  cs: 'latin', sk: 'latin', sl: 'latin', hr: 'latin', bs: 'latin', hu: 'latin', ro: 'latin', sv: 'latin',
  da: 'latin', no: 'latin', nb: 'latin', nn: 'latin', fi: 'latin', et: 'latin', lv: 'latin', lt: 'latin',
  tr: 'latin', vi: 'latin', id: 'latin', ms: 'latin', fil: 'latin', tl: 'latin', sw: 'latin', af: 'latin',
  sq: 'latin', is: 'latin', ca: 'latin', eu: 'latin', gl: 'latin', ga: 'latin', cy: 'latin', mt: 'latin',
  uz: 'latin', az: 'latin', la: 'latin',
  // Cyrillic
  ru: 'eslav', uk: 'eslav', be: 'eslav',
  bg: 'cyrillic', sr: 'cyrillic', mk: 'cyrillic', kk: 'cyrillic', ky: 'cyrillic', mn: 'cyrillic', tg: 'cyrillic',
  // Arabic script
  ar: 'arabic', fa: 'arabic', ur: 'arabic', ps: 'arabic', ku: 'arabic',
  // Han / Japanese / Korean
  zh: 'ch', ja: 'ch', ko: 'korean',
  // Others
  th: 'th', el: 'el', hi: 'devanagari', mr: 'devanagari', ne: 'devanagari', sa: 'devanagari', ta: 'ta', te: 'te',
};

export function primaryLang(code: string): string {
  return code.toLowerCase().split(/[-_]/)[0] ?? '';
}

/** Recognition scripts for the requested languages, in request order, without duplicates. Unknown languages
 *  are dropped; `unsupported` lists them so the caller can decide to fall back. */
export function scriptsForLangs(langs: readonly string[]): { scripts: OcrScript[]; unsupported: string[] } {
  const scripts: OcrScript[] = [];
  const unsupported: string[] = [];
  for (const raw of langs) {
    const lang = primaryLang(raw);
    if (!lang) continue;
    const s = LANG_SCRIPT[lang];
    if (!s) {
      unsupported.push(lang);
      continue;
    }
    if (!scripts.includes(s)) scripts.push(s);
  }
  if (scripts.length === 0) scripts.push('latin');
  return { scripts, unsupported };
}

export function recPinFor(script: string): ModelPin {
  const pin = OCR_MODELS.find((m) => m.kind === 'rec' && m.script === script);
  if (!pin) throw new Error(`no recognition model for script ${script}`);
  return pin;
}

export function charsPinFor(script: string): ModelPin {
  const pin = OCR_MODELS.find((m) => m.kind === 'chars' && m.script === script);
  if (!pin) throw new Error(`no character list for script ${script}`);
  return pin;
}

/** Every file needed to read the given scripts (detection, orientation, and each recogniser + its list). */
export function pinsForScripts(scripts: readonly string[]): ModelPin[] {
  const out: ModelPin[] = OCR_MODELS.filter((m) => m.kind === 'det' || m.kind === 'cls');
  for (const s of scripts) out.push(recPinFor(s), charsPinFor(s));
  return out;
}

export function totalBytes(pins: readonly ModelPin[]): number {
  return pins.reduce((n, p) => n + p.size, 0);
}
