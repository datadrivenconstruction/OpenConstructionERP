// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// @ts-nocheck
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const api = vi.hoisted(() => ({
  meta: vi.fn(),
  profiles: vi.fn(),
  start: vi.fn(),
  startBatch: vi.fn(),
  boqs: vi.fn(),
  sendToBoq: vi.fn(),
  run: vi.fn(),
  candidates: vi.fn(),
  accept: vi.fn(),
  reject: vi.fn(),
  undo: vi.fn(),
  editCandidate: vi.fn(),
}));
const assistant = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../aiTakeoffApi', () => ({ aiTakeoffApi: api, tenantAiApi: {}, assistantApi: assistant }));
vi.mock('@/stores/useToastStore', () => ({ useToastStore: (sel) => sel({ addToast: vi.fn() }) }));

import { AiTakeoffPanel } from '../AiTakeoffPanel';

const cand = (o) => ({
  id: 'c1', type: 'area', page: 1, points: [{ x: 0, y: 0 }, { x: 5, y: 0 }, { x: 5, y: 5 }], value: 10, unit: 'm2', count: null,
  annotation: 'Lawn', group_name: 'Lawn', confidence: 0.9, review_status: 'proposed', class_key: 'lawn', legend_label: 'Lawn',
  match: 'fill', stage: 'vector', reason: 'fill matches legend', unsure: false, unsure_reasons: [], depth_m: null, volume_m3: null, ...o,
});
const runView = (o) => ({
  id: 'r1', status: 'review', project_id: 'p', document_id: 'd', page: 1, profile_key: 'landscape', pipeline: 'vector',
  quality: { class: 'good', reasons: [], signals: {} }, stages: [], legend: [{ label: 'Lawn' }], notes: [], unsure_count: 1,
  provider: null, model_used: null, provider_source: null, total_tokens: 0, cost_usd_estimate: 0, duration_ms: 5,
  proposal_count: 2, accepted_count: 0, failure_reason: null, ...o,
});

function mount(props = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const handlers = { onSuggestions: vi.fn(), onFocus: vi.fn(), onClear: vi.fn(), onClose: vi.fn() };
  render(
    <QueryClientProvider client={qc}>
      <AiTakeoffPanel open projectId="p" documentId="d" page={1} scalePixelsPerUnit={10} group="AI" {...handlers} {...props} />
    </QueryClientProvider>,
  );
  return handlers;
}

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  api.meta.mockResolvedValue({ ai: { configured: false, provider: null, model: null, source: null }, rolling_spend_usd: 0, vector_only_works_without_ai: true });
  api.profiles.mockResolvedValue({ profiles: [{ key: 'landscape', name: 'Landscape', enabled: true, classes: [{ key: 'lawn', label: 'Lawn', geometry: 'area' }] }], geometries: [] });
  api.start.mockResolvedValue(runView({ status: 'queued' }));
  api.startBatch.mockResolvedValue({ runs: [runView({ status: 'queued' })] });
  api.boqs.mockResolvedValue([{ id: 'b1', name: 'Main bill' }]);
  assistant.get.mockResolvedValue({ ai_takeoff: { default_profile_key: '', page_scope: 'current', use_printed_scale: true } });
  api.run.mockResolvedValue(runView());
  api.candidates.mockResolvedValue({ candidates: [cand({ id: 'a' }), cand({ id: 'b', unsure: true, confidence: 0.3, class_key: null })] });
});

describe('AiTakeoffPanel', () => {
  it('says plainly when no AI provider is set and offers the vector run anyway', async () => {
    mount();
    await waitFor(() => expect(screen.getByTestId('ai-run-button')).toBeTruthy());
    expect(await screen.findByText(/Vector analysis still works/)).toBeTruthy();
  });

  it('runs, lists candidates with the drawing quality, and puts proposals on the canvas once', async () => {
    const h = mount();
    fireEvent.click(await screen.findByTestId('ai-run-button'));
    expect(await screen.findAllByTestId('ai-candidate')).toHaveLength(2);
    expect(screen.getByTestId('ai-quality').textContent).toContain('Good drawing');
    await waitFor(() => expect(h.onSuggestions).toHaveBeenCalledTimes(1));
    expect(h.onSuggestions.mock.calls[0][0].map((s) => s.serverId)).toEqual(['a', 'b']);
  });

  it('bulk "accept confident" sends only the safe ids and never acknowledges doubt', async () => {
    api.accept.mockResolvedValue({ confirmed: 1, skipped: 0, unsure_skipped: 0, blocked: 0, measurement_ids: ['a'] });
    const h = mount();
    fireEvent.click(await screen.findByTestId('ai-run-button'));
    await screen.findAllByTestId('ai-candidate');
    fireEvent.click(screen.getByTestId('ai-accept-confident'));
    await waitFor(() => expect(api.accept).toHaveBeenCalled());
    expect(api.accept.mock.calls[0][1]).toMatchObject({ measurement_ids: ['a'], acknowledge_unsure: false });
    await waitFor(() => expect(h.onClear).toHaveBeenCalledWith(['aip_r1_a']));
  });

  it('selecting an unsure row shows the acknowledgement notice and sends the acknowledgement', async () => {
    api.accept.mockResolvedValue({ confirmed: 1, skipped: 0, unsure_skipped: 0, blocked: 0, measurement_ids: ['b'] });
    mount();
    fireEvent.click(await screen.findByTestId('ai-run-button'));
    const rows = await screen.findAllByTestId('ai-candidate');
    fireEvent.click(rows[1].querySelector('input[type=checkbox]'));
    expect(screen.getByTestId('ai-ack-warning')).toBeTruthy();
    fireEvent.click(screen.getByTestId('ai-accept-selected'));
    await waitFor(() => expect(api.accept).toHaveBeenCalled());
    expect(api.accept.mock.calls[0][1]).toMatchObject({ measurement_ids: ['b'], acknowledge_unsure: true });
  });

  it('undo takes back the whole run and clears the canvas', async () => {
    api.undo.mockResolvedValue({ undone: 2, kept_linked: 0 });
    const h = mount();
    fireEvent.click(await screen.findByTestId('ai-run-button'));
    await screen.findAllByTestId('ai-candidate');
    fireEvent.click(screen.getByTestId('ai-undo-run'));
    await waitFor(() => expect(api.undo).toHaveBeenCalledWith('r1'));
    await waitFor(() => expect(h.onClear).toHaveBeenCalledWith(['aip_r1_a', 'aip_r1_b']));
  });

  it('a poor drawing is called poor, in words', async () => {
    api.run.mockResolvedValue(runView({ quality: { class: 'poor', reasons: ['no_dimensions'], signals: {} } }));
    mount();
    fireEvent.click(await screen.findByTestId('ai-run-button'));
    await waitFor(() => expect(screen.getByTestId('ai-quality').textContent).toContain('Poor drawing'));
  });

  it('clicking a row focuses its shape on the page', async () => {
    const h = mount();
    fireEvent.click(await screen.findByTestId('ai-run-button'));
    const rows = await screen.findAllByTestId('ai-candidate');
    fireEvent.click(rows[0].querySelector('button'));
    expect(h.onFocus).toHaveBeenCalledWith('aip_r1_a');
  });
});
