// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The number of a new bill line, in the "gap-of-10" scheme common in
 * estimating software:
 *
 *   01.10, 01.20, 01.30   child positions of section 01
 *   0010, 0020            top-level positions (no section)
 *
 * The gap leaves room for a later 01.15 without renumbering. A section whose
 * lines already count another way keeps its own way. Shared by the BOQ
 * editor and everything that creates a position from elsewhere; the server twin
 * is `BOQService.next_child_ordinal`.
 */

export interface OrdinalRow {
  id: string;
  ordinal?: string | null;
  parent_id?: string | null;
}

/**
 * The number after the sibling suffixes, counted and padded the way they are:
 * mostly multiples of five is the gap-of-ten scheme, anything else ("001",
 * "002") counts one by one.
 */
function nextSuffix(suffixes: readonly string[]): string {
  const numbers = suffixes.map((s) => parseInt(s, 10));
  const sequential = numbers.filter((n) => n % 5 !== 0).length * 2 > numbers.length;
  const width = Math.max(2, ...suffixes.map((s) => s.length));
  return String(Math.max(0, ...numbers) + (sequential ? 1 : 10)).padStart(width, '0');
}

/** The next number in the section, in the scheme its lines already use ("01.30" -> "01.40", "03.005" -> "03.006"). */
export function nextChildOrdinal(parentOrdinal: string, siblings: readonly Pick<OrdinalRow, 'ordinal'>[]): string {
  const prefix = `${parentOrdinal}.`;
  const suffixes: string[] = [];
  for (const sib of siblings) {
    const digits = sib.ordinal?.startsWith(prefix) ? /^\d+/.exec(sib.ordinal.slice(prefix.length)) : null;
    if (digits) suffixes.push(digits[0]);
  }
  return prefix + nextSuffix(suffixes);
}

/** A four-digit multiple of ten above the largest leading number of the bill. */
export function nextTopLevelOrdinal(rows: readonly Pick<OrdinalRow, 'ordinal'>[]): string {
  let maxTop = 0;
  for (const p of rows) {
    const num = parseInt(p.ordinal ?? '', 10);
    if (!isNaN(num) && num > maxTop) maxTop = num;
  }
  return String((Math.floor(maxTop / 10) + 1) * 10).padStart(4, '0');
}

/** Number for a line added to `parentId` (none = top level) that no other line of the bill uses. */
export function nextPositionOrdinal(rows: readonly OrdinalRow[], parentId: string | null | undefined): string {
  const parentOrdinal = parentId ? rows.find((p) => p.id === parentId)?.ordinal : null;
  const candidate = parentOrdinal
    ? nextChildOrdinal(parentOrdinal, rows.filter((p) => p.parent_id === parentId))
    : nextTopLevelOrdinal(rows);
  const taken = new Set(rows.map((p) => p.ordinal));
  if (!taken.has(candidate)) return candidate;
  let i = 1;
  while (taken.has(`${candidate}.${i}`)) i += 1;
  return `${candidate}.${i}`;
}
