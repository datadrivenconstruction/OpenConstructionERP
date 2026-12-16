// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import type { ToolCallInfo } from '../types';

type T = (key: string, o: { defaultValue: string; page?: number }) => string;

/** Which readable step a tool belongs to; tool names and arguments are never shown. */
function stepOf(name: string): 'read' | 'measure' | 'scale' | 'check' | 'boq' | 'search' | 'work' {
  if (name === 'propose_page_scale') return 'scale';
  if (name === 'propose_takeoff_shapes' || name.includes('count_blocks') || name.includes('sum_to_boq')) return 'measure';
  if (name === 'takeoff_explain_quantity' || name === 'bid_find_gaps') return 'check';
  if (name === 'ask_documents' || name.includes('document')) return 'read';
  if (name.includes('boq')) return 'boq';
  if (name.startsWith('search_')) return 'search';
  return 'work';
}

const DEFAULTS: Record<ReturnType<typeof stepOf>, string> = {
  read: 'Reading the drawing...',
  measure: 'Measuring on the drawing...',
  scale: 'Reading the scale...',
  check: 'Checking the quantity...',
  boq: 'Reading the bill of quantities...',
  search: 'Searching the project...',
  work: 'Working on it...',
};

/**
 * One plain line for what the assistant is doing right now: the running tool, else
 * "Writing the answer..." once tools are done and the text has not started.
 */
export function workingStep(calls: ToolCallInfo[], hasText: boolean, t: T): string | null {
  const running = [...calls].reverse().find((c) => c.status === 'running');
  if (running) {
    const step = stepOf(running.name);
    const page = Number(running.input?.page);
    if (step === 'read' && Number.isInteger(page) && page > 0) {
      return t('document_chat.step.read_page', { defaultValue: 'Reading page {{page}}...', page });
    }
    return t(`document_chat.step.${step}`, { defaultValue: DEFAULTS[step] });
  }
  if (hasText) return null;
  if (calls.length > 0) return t('document_chat.step.writing', { defaultValue: 'Writing the answer...' });
  return t('document_chat.step.thinking', { defaultValue: 'Thinking...' });
}
