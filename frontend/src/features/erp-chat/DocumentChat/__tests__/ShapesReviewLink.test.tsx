// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Accepted chat shapes are measurements: the chat offers the viewer's BOQ link flow,
// only when a viewer that can link is mounted.

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('../../actions/api', () => ({
  listChatActions: vi.fn(),
  getChatAction: vi.fn(),
  patchChatAction: vi.fn(),
  applyChatAction: vi.fn(),
  rejectChatAction: vi.fn(),
  applyChatActionsBatch: vi.fn(),
  revertChatAction: vi.fn(),
}));

import { ShapesReview } from '../ShapesReview';
import { suggestedPrompts } from '../suggestedPrompts';
import { useDocumentChatStore } from '../useDocumentChatStore';
import { makeAction } from '../../actions/__tests__/fixtures';

const applied = makeAction({
  status: 'applied',
  preview_kind: 'shapes',
  shapes: [{ id: 's1', type: 'area', page: 1, points: [] }],
  result: { entity_type: 'measurement', entity_id: 'm-42', label: '1 shapes, page 1', url: null },
});

function renderReview(action = applied) {
  const qc = new QueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <ShapesReview action={action} />
    </QueryClientProvider>,
  );
}

describe('ShapesReview link to BOQ', () => {
  beforeEach(() => useDocumentChatStore.setState({ linkHost: false, linkRequest: null }));
  afterEach(cleanup);

  it('asks the viewer to link the accepted measurement', () => {
    useDocumentChatStore.setState({ linkHost: true });
    renderReview();
    fireEvent.click(screen.getByTestId('chat-link-to-boq'));
    expect(useDocumentChatStore.getState().linkRequest?.measurementId).toBe('m-42');
  });

  it('shows no link button without a viewer that can link', () => {
    renderReview();
    expect(screen.queryByTestId('chat-link-to-boq')).toBeNull();
  });

  it('shows no link button while the proposal waits', () => {
    useDocumentChatStore.setState({ linkHost: true });
    renderReview({ ...applied, status: 'proposed', result: null });
    expect(screen.queryByTestId('chat-link-to-boq')).toBeNull();
  });

  it('offers area and BOQ prompts on a drawing', () => {
    const keys = suggestedPrompts('pdf').map((p) => p.key);
    expect(keys).toContain('document_chat.prompt.pdf.paved');
    expect(keys).toContain('document_chat.prompt.pdf.link_boq');
  });
});

describe('plainText', () => {
  it('decodes HTML-escaped action text once', async () => {
    const { plainText } = await import('../../actions/types');
    expect(plainText('Clearing &amp; Grubbing')).toBe('Clearing & Grubbing');
    expect(plainText('a &amp;amp; b')).toBe('a &amp; b');
    expect(plainText('')).toBeNull();
  });
});
