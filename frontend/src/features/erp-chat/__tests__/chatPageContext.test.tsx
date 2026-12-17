// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The page-context registry of the global chat: which module page is open, the
// entity bound to the conversation, the live state, the header and starter prompts.
//
// Run:  npx vitest run src/features/erp-chat/__tests__/chatPageContext.test.tsx --reporter=dot

import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, renderHook } from '@testing-library/react';
import {
  GENERIC_PROMPTS,
  KNOWN_MODULES,
  chatHeaderLabel,
  moduleClientContext,
  moduleForDocumentKind,
  modulePrompts,
  pageStateOf,
  useChatPageContextStore,
  useRegisterChatPageContext,
  type ChatPageContext,
} from '../chatPageContext';

const t = (_key: string, o: Record<string, unknown> & { defaultValue: string }) =>
  o.defaultValue.replace(/\{\{(\w+)\}\}/g, (_m, k: string) => String(o[k] ?? ''));

afterEach(() => {
  cleanup();
  useChatPageContextStore.setState({ context: null, owner: null });
});

describe('registry', () => {
  it('holds the page context while the page is mounted and clears it after', () => {
    const { unmount } = renderHook(() =>
      useRegisterChatPageContext({ module: 'dwg_takeoff', title: 'Level 1', document: { kind: 'dwg', id: 'd-1' } }),
    );
    expect(useChatPageContextStore.getState().context).toMatchObject({ module: 'dwg_takeoff', title: 'Level 1' });
    unmount();
    expect(useChatPageContextStore.getState().context).toBeNull();
  });

  it('the page that registered last wins, and an older page leaving does not clear it', () => {
    const first = renderHook(() => useRegisterChatPageContext({ module: 'boq' }));
    const second = renderHook(() => useRegisterChatPageContext({ module: 'bim' }));
    expect(useChatPageContextStore.getState().context?.module).toBe('bim');
    first.unmount();
    expect(useChatPageContextStore.getState().context?.module).toBe('bim');
    second.unmount();
    expect(useChatPageContextStore.getState().context).toBeNull();
  });

  it('reads the live state at send time through the latest getter', () => {
    let selected = 1;
    const { rerender } = renderHook(() =>
      useRegisterChatPageContext({ module: 'dwg_takeoff', getState: () => ({ selected_count: selected }) }),
    );
    selected = 7;
    rerender();
    expect(useChatPageContextStore.getState().context?.getState?.()).toEqual({ selected_count: 7 });
  });

  it('registers nothing for a page without an entity yet', () => {
    renderHook(() => useRegisterChatPageContext(null));
    expect(useChatPageContextStore.getState().context).toBeNull();
  });

  it('a new entity on the same page replaces the bound document', () => {
    const { rerender } = renderHook(({ id }: { id: string }) =>
      useRegisterChatPageContext({ module: 'pdf_takeoff', document: { kind: 'pdf', id } }), { initialProps: { id: 'a' } });
    rerender({ id: 'b' });
    expect(useChatPageContextStore.getState().context?.document?.id).toBe('b');
  });
});

describe('header', () => {
  it('names the module and the entity', () => {
    const ctx: ChatPageContext = { module: 'pdf_takeoff', title: 'A-101 Ground floor.pdf' };
    expect(chatHeaderLabel(ctx, t)).toBe('Chat · PDF takeoff: A-101 Ground floor.pdf');
  });
  it('falls back to the document title, then to the module alone, then to plain Chat', () => {
    expect(chatHeaderLabel({ module: 'bim', document: { kind: 'bim', id: 'm', title: 'Tower' } }, t)).toBe('Chat · BIM model: Tower');
    expect(chatHeaderLabel({ module: 'tendering' }, t)).toBe('Chat · Tendering');
    expect(chatHeaderLabel(null, t)).toBe('Chat');
  });
});

describe('starter prompts per module', () => {
  it('every known module has four to six of its own', () => {
    for (const module of KNOWN_MODULES) {
      const prompts = modulePrompts(module);
      expect(prompts).not.toBe(GENERIC_PROMPTS);
      expect(prompts.length).toBeGreaterThanOrEqual(4);
      expect(prompts.length).toBeLessThanOrEqual(6);
      expect(new Set(prompts.map((p) => p.key)).size).toBe(prompts.length);
    }
  });
  it('differ between PDF and DWG takeoff', () => {
    expect(modulePrompts('pdf_takeoff').map((p) => p.key)).toContain('document_chat.prompt.pdf.scale');
    expect(modulePrompts('dwg_takeoff').map((p) => p.key)).toContain('document_chat.prompt.dwg.layers');
  });
  it('an unknown module or none gets the generic set', () => {
    expect(modulePrompts('survey')).toBe(GENERIC_PROMPTS);
    expect(modulePrompts(null)).toBe(GENERIC_PROMPTS);
  });
  it('every kind of document maps to a known module', () => {
    for (const kind of ['pdf', 'dwg', 'bim', 'boq', 'document', 'bid_package', 'change_order'] as const) {
      expect(KNOWN_MODULES).toContain(moduleForDocumentKind(kind));
    }
  });
});

describe('live state sent with a message', () => {
  it('keeps scalars and short string lists and drops the rest', () => {
    const state = pageStateOf({
      module: 'dwg_takeoff',
      getState: () => ({
        units: 'mm',
        selected_count: 3,
        calibrated: false,
        layers_hidden: ['A', 'B', 7],
        nested: { a: 1 },
        nan: Number.NaN,
        'Bad Key': 1,
        long: 'x'.repeat(500),
      }),
    });
    expect(state).toEqual({ units: 'mm', selected_count: 3, calibrated: false, layers_hidden: ['A', 'B', '7'], long: 'x'.repeat(200) });
  });
  it('a getter that throws sends no state, never breaks the message', () => {
    expect(pageStateOf({ module: 'bim', getState: () => { throw new Error('boom'); } })).toEqual({});
  });
  it('adds module and state to the client context, nothing without a page', () => {
    expect(moduleClientContext(null)).toEqual({});
    expect(moduleClientContext({ module: 'boq' })).toEqual({ module: 'boq' });
    expect(moduleClientContext({ module: 'boq', getState: () => ({ positions: 12 }) })).toEqual({ module: 'boq', state: { positions: 12 } });
  });
});
