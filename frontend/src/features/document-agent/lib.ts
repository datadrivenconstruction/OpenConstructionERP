// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { fmtList } from '@/shared/lib/formatters';
import type { Citation, Clause } from './api';

export const CATEGORY_LABEL: Record<string, string> = {
  payment_terms: 'Payment terms',
  retention: 'Retention',
  liquidated_damages: 'Liquidated damages',
  change_procedure: 'Change procedure',
  notice_time_bar: 'Notice and time bars',
  termination_convenience: 'Termination for convenience',
};

/** "p. 4 ¶ 2 · cl. 14.3", "p. 2 · table 1 r3 c3 (Rate)", "response ¶ 1". */
export function locatorText(c: Citation): string {
  const parts: string[] = [];
  if (c.field) parts.push(c.field);
  if (c.page != null) parts.push(`p. ${c.page}`);
  if (c.kind === 'cell') parts.push(`table ${c.table ?? 1} r${c.row} c${c.col}${c.column ? ` (${c.column})` : ''}`);
  else if (c.paragraph != null) parts.push(`¶ ${c.paragraph}`);
  let out = parts.join(' ');
  if (c.clause) out += ` · cl. ${c.clause}`;
  return out;
}

/** Link that opens the source at the cited page (documents) or record (RFIs). */
export function citationHref(c: Citation, link: string): string {
  if (c.source_kind === 'document' && c.page != null) {
    if (/[?&]page=\d+/.test(link)) return link.replace(/([?&]page=)\d+/, `$1${c.page}`);
    return `${link}${link.includes('?') ? '&' : '?'}page=${c.page}`;
  }
  return link;
}

export function clauseSummary(c: Clause): string {
  const v = c.values;
  switch (c.category) {
    case 'retention':
      return v.percent != null ? `${v.percent} %${v.release_terms ? ', with release terms' : ', no release terms'}` : '';
    case 'payment_terms':
      return fmtList(
        [v.days != null ? `${v.days} ${v.day_basis ?? 'calendar'} days` : '', v.pay_when_paid ? 'pay-when-paid' : ''].filter(Boolean),
      );
    case 'liquidated_damages': {
      const money = v.rate_money as { amount?: number; currency?: string } | null;
      const rate = v.rate_percent != null ? `${v.rate_percent} %` : money?.amount != null ? `${money.currency ?? ''} ${money.amount}`.trim() : '';
      const per = v.per ? ` per ${v.per}` : '';
      const cap = v.cap_percent != null ? `, cap ${v.cap_percent} %` : ', no cap stated';
      return `${rate}${per}${cap}`.replace(/^, /, '');
    }
    case 'notice_time_bar':
      return v.days != null ? `${v.days} days` : '';
    case 'change_procedure':
      return v.in_writing ? 'in writing' : '';
    default:
      return '';
  }
}

export const REFUSAL: Record<string, string> = {
  no_text: 'This document has no readable text yet. Upload a text PDF or wait for indexing.',
  not_in_document: 'The document does not answer this. Nothing is shown rather than a guess.',
  no_citation: 'No statement could be tied to a page and paragraph, so none is shown.',
};
