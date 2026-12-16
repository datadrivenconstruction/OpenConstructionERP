// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import type { DocumentKind } from './types';

export interface SuggestedPrompt {
  /** i18n key; the English text is the fallback. */
  key: string;
  text: string;
}

const common: SuggestedPrompt[] = [
  { key: 'document_chat.prompt.explain_number', text: 'Explain this number' },
];

const byKind: Record<DocumentKind, SuggestedPrompt[]> = {
  pdf: [
    { key: 'document_chat.prompt.pdf.measure', text: 'Measure areas on this page' },
    { key: 'document_chat.prompt.pdf.paved', text: 'Find the driveway, patio and lawn areas on this page' },
    { key: 'document_chat.prompt.pdf.link_boq', text: 'Which measurements on this page are not linked to the BOQ?' },
    { key: 'document_chat.prompt.pdf.scale', text: 'Check the scale of this page' },
    { key: 'document_chat.prompt.pdf.spec', text: 'What does the spec say about this?' },
  ],
  dwg: [
    { key: 'document_chat.prompt.dwg.count', text: 'Count all blocks by name' },
    { key: 'document_chat.prompt.dwg.layers', text: 'Which layers hold the most objects?' },
  ],
  bim: [
    { key: 'document_chat.prompt.bim.sum', text: 'Sum the volume of the selected elements' },
    { key: 'document_chat.prompt.bim.unlinked', text: 'Which elements are not linked to the BOQ?' },
  ],
  boq: [
    { key: 'document_chat.prompt.boq.markup', text: 'Add a 10 % markup to this section' },
    { key: 'document_chat.prompt.boq.missing', text: 'Find missing items' },
  ],
  document: [
    { key: 'document_chat.prompt.document.summary', text: 'Summarise this document with page references' },
    { key: 'document_chat.prompt.document.requirements', text: 'List the requirements that affect cost' },
  ],
  bid_package: [
    { key: 'document_chat.prompt.bid.gaps', text: 'Find missing items in the bids' },
    { key: 'document_chat.prompt.bid.who', text: 'Which bidder left out the most lines?' },
  ],
  change_order: [
    { key: 'document_chat.prompt.co.draft', text: 'Draft a change order for the extra work' },
    { key: 'document_chat.prompt.co.impact', text: 'What is the cost impact of this change?' },
  ],
};

/** The prompts offered under the composer for a kind of document, same shape everywhere. */
export function suggestedPrompts(kind: DocumentKind): SuggestedPrompt[] {
  return [...byKind[kind], ...common];
}
