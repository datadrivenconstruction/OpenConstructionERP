// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Reads a requirement source file in the browser into the rows the ingest API
// takes: a delimited table (CSV, TSV or semicolon, first line is the header) or
// a JSON array of objects. The content hash is what the module compares to tell
// an unchanged source from a changed one.

export interface ParsedSource {
  columns: string[];
  rows: Record<string, string>[];
}

/** The delimiter of the header line: the one of `,`, `;`, tab that occurs most outside quotes. */
export function sniffDelimiter(headerLine: string): string {
  const counts: Record<string, number> = { ',': 0, ';': 0, '\t': 0 };
  let quoted = false;
  for (const ch of headerLine) {
    if (ch === '"') quoted = !quoted;
    else if (!quoted && ch in counts) counts[ch] = (counts[ch] ?? 0) + 1;
  }
  return Object.entries(counts).sort((a, b) => b[1] - a[1])[0]![0];
}

function splitRecords(text: string, delimiter: string): string[][] {
  const records: string[][] = [];
  let field = '';
  let record: string[] = [];
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]!;
    if (quoted) {
      if (ch === '"' && text[i + 1] === '"') {
        field += '"';
        i++;
      } else if (ch === '"') {
        quoted = false;
      } else {
        field += ch;
      }
    } else if (ch === '"') {
      quoted = true;
    } else if (ch === delimiter) {
      record.push(field);
      field = '';
    } else if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && text[i + 1] === '\n') i++;
      record.push(field);
      records.push(record);
      record = [];
      field = '';
    } else {
      field += ch;
    }
  }
  if (field !== '' || record.length) {
    record.push(field);
    records.push(record);
  }
  return records.filter((r) => r.some((cell) => cell.trim() !== ''));
}

/** Parse a delimited table whose first record names the columns. */
export function parseDelimited(text: string): ParsedSource {
  const clean = text.replace(/^\uFEFF/, '');
  const firstLine = clean.split(/\r?\n/, 1)[0] ?? '';
  const records = splitRecords(clean, sniffDelimiter(firstLine));
  const [header, ...body] = records;
  if (!header) return { columns: [], rows: [] };
  const columns = header.map((c) => c.trim());
  const rows = body.map((cells) => {
    const row: Record<string, string> = {};
    columns.forEach((col, i) => {
      if (col) row[col] = (cells[i] ?? '').trim();
    });
    return row;
  });
  return { columns: columns.filter(Boolean), rows };
}

/** Parse a JSON array of flat objects; values become strings. */
export function parseJsonRows(text: string): ParsedSource {
  const data: unknown = JSON.parse(text);
  if (!Array.isArray(data)) return { columns: [], rows: [] };
  const columns: string[] = [];
  const rows = data
    .filter((item): item is Record<string, unknown> => !!item && typeof item === 'object' && !Array.isArray(item))
    .map((item) => {
      const row: Record<string, string> = {};
      for (const [key, value] of Object.entries(item)) {
        if (!columns.includes(key)) columns.push(key);
        row[key] = value == null ? '' : String(value);
      }
      return row;
    });
  return { columns, rows };
}

export function parseSourceText(fileName: string, text: string): ParsedSource {
  return /\.json$/i.test(fileName) ? parseJsonRows(text) : parseDelimited(text);
}

/** SHA-256 of the text as 64 lowercase hex characters. */
export async function contentHash(text: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('');
}

/** SHA-256 of a file's bytes: how the server hashes an .xlsx it parsed. */
export async function fileBytesHash(file: Blob): Promise<string> {
  const buffer =
    typeof file.arrayBuffer === 'function'
      ? await file.arrayBuffer()
      : await new Promise<ArrayBuffer>((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result as ArrayBuffer);
          reader.onerror = () => reject(reader.error);
          reader.readAsArrayBuffer(file);
        });
  const digest = await crypto.subtle.digest('SHA-256', buffer);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('');
}

export const isXlsx = (name: string) => /\.xlsx$/i.test(name);

/** Read a picked file as text; `File.text()` is missing in some test environments. */
export function readFileText(file: File): Promise<string> {
  if (typeof file.text === 'function') return file.text();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ''));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(file);
  });
}
