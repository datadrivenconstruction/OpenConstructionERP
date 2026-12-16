// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// @ts-nocheck
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const assistant = vi.hoisted(() => ({ get: vi.fn(), save: vi.fn(), undo: vi.fn() }));
const api = vi.hoisted(() => ({ profiles: vi.fn() }));
vi.mock('../aiTakeoffApi', () => ({ aiTakeoffApi: api, assistantApi: assistant, tenantAiApi: {} }));
vi.mock('@/stores/useToastStore', () => ({ useToastStore: (sel) => sel({ addToast: vi.fn() }) }));
vi.mock('../AiProfilesDialog', async (importOriginal) => ({ ...(await importOriginal()), AiProfilesDialog: ({ open }) => (open ? <div data-testid="profiles-open" /> : null) }));

import { AiAssistantSettings, assistantFormErrors, INSTRUCTIONS_LIMIT } from '../AiAssistantSettings';
import { toggleExtract } from '../AiProfilesDialog';
import { groupCandidates, overridesSummary, parsePagesInput, sendableIds } from '../lib';

const view = () => ({
  document_chat: { model: '', temperature: 0.2, instructions: '', allowed_actions: 'all' },
  ai_takeoff: {
    model: '', temperature: 0, min_confidence: 0.7, instructions: '', default_profile_key: '',
    label_tolerance_pct: 2, require_calibration: true, use_printed_scale: true, page_scope: 'current',
  },
  can_undo: false, updated_by: '', action_levels: [], page_scopes: [],
});

function mount() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <AiAssistantSettings />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  Object.values(assistant).forEach((f) => f.mockReset());
  api.profiles.mockResolvedValue({ profiles: [{ key: 'landscape', name: 'Landscape', enabled: true, classes: [] }], geometries: [] });
  assistant.get.mockResolvedValue(view());
  assistant.save.mockImplementation(async (b) => ({ ...view(), ...b }));
});

describe('AiAssistantSettings', () => {
  it('shows chat and takeoff as separate blocks and saves both', async () => {
    mount();
    await screen.findByTestId('ai-settings-chat');
    expect(screen.getByTestId('ai-settings-takeoff')).toBeTruthy();
    fireEvent.change(screen.getByTestId('ai-chat-instructions'), { target: { value: 'hardscape, softscape; SF/LF/CY/EA' } });
    fireEvent.change(screen.getByTestId('ai-chat-level'), { target: { value: 'measure' } });
    await waitFor(() => expect(screen.getByRole('option', { name: 'Landscape' })).toBeTruthy());
    fireEvent.change(screen.getByTestId('ai-default-profile'), { target: { value: 'landscape' } });
    fireEvent.click(screen.getByTestId('ai-settings-save'));
    await waitFor(() => expect(assistant.save).toHaveBeenCalled());
    const body = assistant.save.mock.calls[0][0];
    expect(body.document_chat.instructions).toBe('hardscape, softscape; SF/LF/CY/EA');
    expect(body.document_chat.allowed_actions).toBe('measure');
    expect(body.ai_takeoff.default_profile_key).toBe('landscape');
  });

  it('blocks saving an out-of-range value and says why', async () => {
    mount();
    await screen.findByTestId('ai-label-tolerance');
    fireEvent.change(screen.getByTestId('ai-label-tolerance'), { target: { value: '80' } });
    expect(screen.getByTestId('ai-settings-errors')).toBeTruthy();
    expect(screen.getByTestId('ai-settings-save').hasAttribute('disabled')).toBe(true);
  });

  it('opens the trade profiles from the takeoff block', async () => {
    mount();
    fireEvent.click(await screen.findByTestId('ai-settings-profiles'));
    expect(screen.getByTestId('profiles-open')).toBeTruthy();
  });

  it('offers undo only when there is a previous version', async () => {
    assistant.get.mockResolvedValue({ ...view(), can_undo: true });
    mount();
    const btn = await screen.findByTestId('ai-settings-undo');
    await waitFor(() => expect(btn.hasAttribute('disabled')).toBe(false));
  });
});

describe('form and review helpers', () => {
  it('validates like the server', () => {
    const v = view();
    expect(assistantFormErrors(v)).toEqual([]);
    v.ai_takeoff.min_confidence = 2;
    v.document_chat.instructions = 'x'.repeat(INSTRUCTIONS_LIMIT + 1);
    expect(assistantFormErrors(v)).toEqual(['min_confidence', 'chat_instructions']);
  });

  it('never leaves a profile with nothing to extract', () => {
    expect(toggleExtract(['area'], 'area')).toEqual(['area']);
    expect(toggleExtract(['area'], 'volume')).toEqual(['area', 'volume']);
  });

  it('reads page ranges', () => {
    expect(parsePagesInput('3-5, 8, x')).toEqual([3, 4, 5, 8]);
  });

  it('groups candidates by item with the drawing-label flags', () => {
    const c = (o) => ({ id: o.id, type: 'area', value: 1, unit: 'm2', count: null, group_name: 'Pavers', class_key: 'walkway', review_status: 'proposed', ...o });
    const groups = groupCandidates([
      c({ id: 'a', review: { quantity: 375, unit: 'SF', drawing_label: '375 SF', label_diff_pct: 0, label_flag: false } }),
      c({ id: 'b', review: { quantity: 100, unit: 'SF', drawing_label: '90 SF', label_diff_pct: 11.1, label_flag: true } }),
    ]);
    expect(groups).toHaveLength(1);
    expect(groups[0]).toMatchObject({ total: 475, unit: 'SF', flagged: 1 });
    expect(sendableIds([c({ id: 'x', review_status: 'confirmed' }), c({ id: 'y', review_status: 'confirmed', linked_boq_position_id: 'p' })])).toEqual(['x']);
  });

  it('summarises the overrides that produced a run', () => {
    expect(overridesSummary({ only: ['path lights'], classes: { pavers: { unit: 'SF' } } })).toBe('only: path lights · pavers: unit SF');
  });
});
