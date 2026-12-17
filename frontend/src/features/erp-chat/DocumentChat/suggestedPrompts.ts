// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { moduleForDocumentKind, modulePrompts, type SuggestedPrompt } from '../chatPageContext';
import type { DocumentKind } from './types';

export type { SuggestedPrompt };

/** The prompts offered for a kind of document: those of the module it belongs to. */
export function suggestedPrompts(kind: DocumentKind): SuggestedPrompt[] {
  return modulePrompts(moduleForDocumentKind(kind));
}
