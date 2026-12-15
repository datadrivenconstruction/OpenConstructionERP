// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Trade template wizard step and the per-position pricing mode switch.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const tools = vi.hoisted(() => ({
  tradeTemplates: vi.fn(),
  createFromTradeTemplate: vi.fn(),
  setPricingMode: vi.fn(),
}));

vi.mock('./estimateToolsApi', async () => {
  const actual = await vi.importActual<typeof import('./estimateToolsApi')>('./estimateToolsApi');
  return { ...actual, estimateToolsApi: { ...actual.estimateToolsApi, ...tools } };
});

import { TradeTemplatePicker } from './TradeTemplatePicker';
import { PricingModeSwitch } from './PricingModeSwitch';

const LANDSCAPE = {
  id: 'trade_landscape',
  name: 'Landscape project',
  description: 'Demolition, hardscape, softscape, irrigation and lighting',
  standard: '',
  icon: 'Trees',
  country: null,
  section_count: 2,
  subsection_count: 3,
  sections: [
    { ordinal: '01', description: 'Demolition', subsections: [{ ordinal: '01.01', description: 'Site clearing' }] },
    {
      ordinal: '02',
      description: 'Hardscape',
      subsections: [
        { ordinal: '02.01', description: 'Excavation and base' },
        { ordinal: '02.02', description: 'Paving' },
      ],
    },
  ],
};

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

beforeEach(() => {
  Object.values(tools).forEach((m) => m.mockReset());
});
afterEach(cleanup);

describe('TradeTemplatePicker', () => {
  it('asks the server for the market of the project and shows what a pick will create', async () => {
    tools.tradeTemplates.mockResolvedValue({ items: [LANDSCAPE], total: 1, offset: 0, limit: 100 });
    wrap(<TradeTemplatePicker projectId="p1" country="DE" onCreated={vi.fn()} />);

    fireEvent.click(await screen.findByText('Landscape project'));

    expect(tools.tradeTemplates).toHaveBeenCalledWith('DE');
    const tree = screen.getByTestId('trade-template-sections');
    expect(tree.textContent).toContain('02 Hardscape');
    expect(tree.textContent).toContain('02.02 Paving');
  });

  it('creates the estimate and hands its id on', async () => {
    tools.tradeTemplates.mockResolvedValue({ items: [LANDSCAPE], total: 1, offset: 0, limit: 100 });
    tools.createFromTradeTemplate.mockResolvedValue({ boq_id: 'b9', name: 'Landscape project', section_count: 2 });
    const onCreated = vi.fn();
    wrap(<TradeTemplatePicker projectId="p1" onCreated={onCreated} />);

    fireEvent.click(await screen.findByText('Landscape project'));
    fireEvent.click(screen.getByRole('button', { name: /create estimate/i }));

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith('b9'));
    expect(tools.createFromTradeTemplate).toHaveBeenCalledWith('trade_landscape', {
      project_id: 'p1',
      country: null,
    });
  });

  it('says so when the estimate could not be created', async () => {
    tools.tradeTemplates.mockResolvedValue({ items: [LANDSCAPE], total: 1, offset: 0, limit: 100 });
    tools.createFromTradeTemplate.mockRejectedValue(new Error('boom'));
    wrap(<TradeTemplatePicker projectId="p1" onCreated={vi.fn()} />);

    fireEvent.click(await screen.findByText('Landscape project'));
    fireEvent.click(screen.getByRole('button', { name: /create estimate/i }));

    expect(await screen.findByRole('alert')).toBeTruthy();
  });
});

describe('PricingModeSwitch', () => {
  it('sends the quoted rate when switching to a unit price', async () => {
    tools.setPricingMode.mockResolvedValue({ id: 'x', pricing_mode: 'unit_price', modes: [], unit_rate: '140', total: '', hours: {} });
    const onChanged = vi.fn();
    render(<PricingModeSwitch positionId="pos1" mode="resource_buildup" unitRate="125" hasResources onChanged={onChanged} />);

    fireEvent.click(screen.getByRole('radio', { name: /unit price/i }));

    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(tools.setPricingMode).toHaveBeenCalledWith('pos1', { mode: 'unit_price', unit_rate: '125' });
  });

  it('switches back to the build-up without a rate', async () => {
    tools.setPricingMode.mockResolvedValue({ id: 'x', pricing_mode: 'resource_buildup', modes: [], unit_rate: '125', total: '', hours: {} });
    render(<PricingModeSwitch positionId="pos1" mode="unit_price" unitRate="140" hasResources />);

    fireEvent.click(screen.getByRole('radio', { name: /resource build-up/i }));

    await waitFor(() => expect(tools.setPricingMode).toHaveBeenCalledWith('pos1', { mode: 'resource_buildup' }));
  });

  it('does not offer a build-up on a position without resource rows', () => {
    render(<PricingModeSwitch positionId="pos1" mode={null} unitRate="10" hasResources={false} />);

    expect((screen.getByRole('radio', { name: /resource build-up/i }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId('pricing-mode-rate')).toBeTruthy();
  });
});
