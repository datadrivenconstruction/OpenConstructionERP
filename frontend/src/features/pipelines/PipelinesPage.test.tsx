// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const updateMutateAsync = vi.fn().mockResolvedValue({});
const runMutateAsync = vi.fn().mockResolvedValue({ run_id: 'r1' });
let pipelineState: Record<string, unknown> = {};

vi.mock('./api', async () => {
  const actual = await vi.importActual<typeof import('./api')>('./api');
  const idle = { data: undefined, isLoading: false, isError: false, refetch: vi.fn(), dataUpdatedAt: 0 };
  return {
    ...actual,
    useNodeTypes: () => ({ ...idle, data: [] }),
    usePipeline: () => ({ ...idle, ...pipelineState }),
    usePipelineRuns: () => ({ ...idle, data: [] }),
    usePipelineRun: () => idle,
    useCreatePipeline: () => ({ mutateAsync: vi.fn(), isPending: false }),
    useUpdatePipeline: () => ({ mutateAsync: updateMutateAsync, isPending: false }),
    useRunPipeline: () => ({ mutateAsync: runMutateAsync, isPending: false }),
  };
});
vi.mock('./canvas/PipelineCanvas', () => ({ PipelineCanvas: () => <div /> }));
vi.mock('./components/NodePalette', () => ({ NodePalette: ({ collapsed }: { collapsed: boolean }) => <div data-testid="pipeline-palette" data-collapsed={String(collapsed)} /> }));
vi.mock('./components/InspectorPanel', () => ({ InspectorPanel: ({ collapsed }: { collapsed: boolean }) => <div data-testid="pipeline-inspector" data-collapsed={String(collapsed)} /> }));
vi.mock('./components/RunDock', () => ({ RunDock: () => <div /> }));
vi.mock('./components/PipelineLibraryModal', () => ({
  PipelineLibraryModal: ({ onDeleted }: { onDeleted?: (id: string) => void }) => (
    <button data-testid="lib-delete" onClick={() => onDeleted?.('p1')} />
  ),
}));
vi.mock('@/shared/ui', () => ({
  BetaBanner: () => <div data-testid="beta-banner" />,
  EmptyState: () => <div />,
  OnboardingTour: () => null,
}));
vi.mock('./canvas/PipelineToolbar', () => ({
  PipelineToolbar: ({ onRun }: { onRun: () => void }) => (
    <button data-testid="run" onClick={onRun} />
  ),
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (_k: string, o?: { defaultValue?: string }) => o?.defaultValue ?? _k,
  }),
}));

import { PipelinesPage } from './PipelinesPage';
import { usePipelineStore } from './usePipelineStore';

function mount() {
  const qc = new QueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/pipelines?id=p1']}>
        <PipelinesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('PipelinesPage', () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    pipelineState = {};
    usePipelineStore.getState().reset();
  });

  it('starts with both side panels expanded on a desktop width', () => {
    mount();
    expect(screen.getByTestId('pipeline-palette').dataset.collapsed).toBe('false');
    expect(screen.getByTestId('pipeline-inspector').dataset.collapsed).toBe('false');
  });

  it('starts with both side panels collapsed on a phone width', () => {
    const prev = window.innerWidth;
    window.innerWidth = 390;
    try {
      mount();
      expect(screen.getByTestId('pipeline-palette').dataset.collapsed).toBe('true');
      expect(screen.getByTestId('pipeline-inspector').dataset.collapsed).toBe('true');
    } finally {
      window.innerWidth = prev;
    }
  });

  it('has no beta banner', () => {
    mount();
    expect(screen.queryByTestId('beta-banner')).toBeNull();
  });

  it('shows a load error instead of the empty-canvas guidance', () => {
    pipelineState = { isError: true };
    mount();
    expect(screen.getByTestId('pipeline-load-error')).toBeTruthy();
  });

  it('saves unsaved edits before running so the run uses the edited graph', async () => {
    mount();
    usePipelineStore.getState().markSaved('p1');
    usePipelineStore.getState().patchMeta({ name: 'edited' });
    usePipelineStore.setState({ dirty: true });
    fireEvent.click(screen.getByTestId('run'));
    await waitFor(() => expect(runMutateAsync).toHaveBeenCalled());
    expect(updateMutateAsync).toHaveBeenCalledTimes(1);
    expect(updateMutateAsync.mock.invocationCallOrder[0]!).toBeLessThan(
      runMutateAsync.mock.invocationCallOrder[0]!,
    );
  });

  it('detaches the open pipeline from the store when it is deleted', () => {
    mount();
    usePipelineStore.getState().markSaved('p1');
    fireEvent.click(screen.getByTestId('lib-delete'));
    const { meta, dirty } = usePipelineStore.getState();
    expect(meta.id).toBeNull();
    expect(dirty).toBe(true);
  });

  it('keeps an unrelated open pipeline when another one is deleted', () => {
    mount();
    usePipelineStore.getState().markSaved('other');
    fireEvent.click(screen.getByTestId('lib-delete'));
    expect(usePipelineStore.getState().meta.id).toBe('other');
  });
});
