// @ts-nocheck
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import { RelinkBanner } from './RelinkBanner';
import { AutolinkOfferCard } from './AutolinkOfferCard';
import { ModelCarryPanel } from './ModelCarryPanel';
import { readLinkRelink, relinkApi } from './relinkApi';
import { scheduleApi } from './api';

vi.mock('./api', () => ({ scheduleApi: { getGantt: vi.fn() } }));
vi.mock('./relinkApi', async (orig) => {
  const real = await orig();
  return {
    ...real,
    relinkApi: { previewAutolink: vi.fn(), applyAutolink: vi.fn(), previewCarry: vi.fn(), applyCarry: vi.fn() },
  };
});

function wrap(ui) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

beforeEach(() => vi.clearAllMocks());

describe('RelinkBanner', () => {
  it('reads link_relink from model metadata', () => {
    expect(readLinkRelink({ link_relink: { rematched: 4, lost: 1 } })).toEqual({ rematched: 4, lost: 1 });
    expect(readLinkRelink({})).toBeNull();
  });

  it('lists exactly the activities the backend reports as lost', async () => {
    scheduleApi.getGantt.mockResolvedValue({
      activities: [
        { id: 'a1', name: 'Pour slab', wbs_code: '1.1', bim_element_ids: ['x'] },
        { id: 'a2', name: 'Erect walls', wbs_code: '1.2', bim_element_ids: [] },
      ],
    });
    wrap(<RelinkBanner scheduleId="s1" relink={{ rematched: 1, lost: 1, lost_activity_ids: ['a1'], lost_activity_count: 1 }} />);
    fireEvent.click(screen.getByText('Show lost activities'));
    const list = await screen.findByTestId('relink-lost-list');
    await waitFor(() => expect(list.textContent).toContain('Pour slab'));
    expect(list.textContent).not.toContain('Erect walls');
  });

  it('shows the counts and lists activities with no linked elements', async () => {
    scheduleApi.getGantt.mockResolvedValue({
      activities: [
        { id: 'a1', name: 'Pour slab', wbs_code: '1.1', bim_element_ids: [] },
        { id: 'a2', name: 'Erect walls', wbs_code: '1.2', bim_element_ids: ['e1'] },
      ],
    });
    wrap(<RelinkBanner scheduleId="s1" relink={{ rematched: 7, lost: 2 }} />);
    expect(screen.getByTestId('relink-banner').textContent).toContain('7 links carried to the new model, 2 lost');
    fireEvent.click(screen.getByText('Show lost activities'));
    const list = await screen.findByTestId('relink-lost-list');
    await waitFor(() => expect(list.textContent).toContain('Pour slab'));
    expect(list.textContent).not.toContain('Erect walls');
    expect(scheduleApi.getGantt).toHaveBeenCalledWith('s1');
  });
});

describe('AutolinkOfferCard', () => {
  const offer = { model_version_id: 'm1', activities: 10, will_link: 6, already_linked: 0, no_rule: 4, no_elements: 0, elements: 120 };

  it('previews samples and applies through the autolink endpoint, Dismiss hides it', async () => {
    relinkApi.previewAutolink.mockResolvedValue({
      activities: [{ activity_id: 'a1', activity_name: 'Walls L1', status: 'matched', matched_count: 12 }],
    });
    relinkApi.applyAutolink.mockResolvedValue({ applied: true });
    wrap(<AutolinkOfferCard scheduleId="s1" offer={offer} />);
    expect((await screen.findByTestId('autolink-offer-samples')).textContent).toContain('Walls L1');
    fireEvent.click(screen.getByText('Apply'));
    await waitFor(() => expect(relinkApi.applyAutolink).toHaveBeenCalledWith('s1', 'm1'));
    await waitFor(() => expect(screen.queryByTestId('autolink-offer')).toBeNull());
  });

  it('dismisses without calling apply, and renders nothing when nothing can link', async () => {
    relinkApi.previewAutolink.mockResolvedValue({ activities: [] });
    const { unmount } = wrap(<AutolinkOfferCard scheduleId="s1" offer={offer} />);
    fireEvent.click(await screen.findByText('Dismiss'));
    expect(screen.queryByTestId('autolink-offer')).toBeNull();
    expect(relinkApi.applyAutolink).not.toHaveBeenCalled();
    unmount();
    wrap(<AutolinkOfferCard scheduleId="s1" offer={{ ...offer, will_link: 0 }} />);
    expect(screen.queryByTestId('autolink-offer')).toBeNull();
  });
});

describe('ModelCarryPanel', () => {
  const models = [{ id: 'new', name: 'Model v2' }, { id: 'old', name: 'Model v1' }];
  const preview = {
    applied: false,
    scope: { added: ['k-add'], removed: ['k-rem'], changed: ['k-chg'], added_count: 1, removed_count: 1, changed_count: 1 },
    activities: [{ activity_id: 'a1', activity_name: 'Walls L1', carried: 5, removed_keys: ['k-rem'], removed_count: 1 }],
    carried_total: 5,
    removed_total: 1,
  };

  it('compares two models, lists the scope and carries links', async () => {
    relinkApi.previewCarry.mockResolvedValue(preview);
    relinkApi.applyCarry.mockResolvedValue({ ...preview, applied: true });
    wrap(<ModelCarryPanel scheduleId="s1" models={models} />);
    fireEvent.click(screen.getByText('Compare'));
    await screen.findByTestId('carry-activities');
    expect(relinkApi.previewCarry).toHaveBeenCalledWith('s1', 'old', 'new');
    expect(screen.getByTestId('carry-scope-success').textContent).toContain('k-add');
    expect(screen.getByTestId('carry-scope-error').textContent).toContain('k-rem');
    expect(screen.getByTestId('carry-activities').textContent).toContain('Walls L1');
    fireEvent.click(screen.getByText('Carry links'));
    await waitFor(() => expect(relinkApi.applyCarry).toHaveBeenCalledWith('s1', 'old', 'new'));
    await waitFor(() => expect(screen.queryByText('Carry links')).toBeNull());
  });

  it('renders nothing with fewer than two models', () => {
    wrap(<ModelCarryPanel scheduleId="s1" models={[models[0]]} />);
    expect(screen.queryByTestId('model-carry-panel')).toBeNull();
  });
});
