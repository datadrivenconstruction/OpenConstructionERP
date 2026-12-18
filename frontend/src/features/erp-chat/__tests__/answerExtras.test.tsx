// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { AdvisorRedirect } from '../AdvisorRedirect';
import { AnswerExtras, answerOptions, questionBefore } from '../AnswerExtras';
import { FocusBar } from '../DocumentChat/FocusBar';
import InputBar from '../full-page/left/InputBar';
import { AdvisorBar, knownRegion, regionLabel } from '../full-page/AdvisorBar';

vi.mock('@/features/voice/VoiceDictation', () => ({ VoiceDictation: () => null, appendDictation: () => '' }));

const apiGet = vi.hoisted(() => vi.fn());
vi.mock('@/shared/lib/api', async (orig) => ({ ...(await orig<object>()), apiGet }));
vi.mock('@/shared/ui/DataPaths/DataPathsButton', () => ({ DataPathsButton: () => null }));

afterEach(cleanup);

describe('choices of a clarifying question', () => {
  it('become buttons only when a question ends in a short list without figures', () => {
    expect(answerOptions('Which grade?\n1. C25/30\n2. **C30/37**\n')).toEqual(['C25/30', 'C30/37']);
    expect(answerOptions('The rates are:\n1. Plaster\n2. Paint')).toEqual([]);
    expect(answerOptions('Compare?\n1. Plaster: 25 EUR/m2\n2. Paint: 8 EUR/m2')).toEqual([]);
    expect(answerOptions('Which?\n1. A\n2. B\nTell me.')).toEqual([]);
  });

  it('sends the picked choice and carries the question into the quick estimate', () => {
    const onPick = vi.fn();
    const messages = [
      { role: 'user', content: 'plaster & paint' },
      { role: 'assistant', content: 'Which region?\n1. Berlin\n2. London' },
    ];
    render(
      <MemoryRouter>
        <AnswerExtras text={messages[1]!.content} question={questionBefore(messages, 1)} costBased onPick={onPick} />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'London' }));
    expect(onPick).toHaveBeenCalledWith('London');
    expect(screen.getByRole('link').getAttribute('href')).toBe('/ai-estimate?tab=text&q=plaster%20%26%20paint');
  });
});

describe('the former advisor address', () => {
  it('opens the chat in advisor mode with the question and region kept', () => {
    const Here = () => {
      const l = useLocation();
      return <p>{l.pathname + l.search}</p>;
    };
    render(
      <MemoryRouter initialEntries={['/advisor?q=steel&region=DE_BERLIN']}>
        <Routes>
          <Route path="/advisor" element={<AdvisorRedirect />} />
          <Route path="/chat" element={<Here />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByText('/chat?q=steel&region=DE_BERLIN&mode=advisor')).toBeTruthy();
    expect([knownRegion('DE_BERLIN'), knownRegion('<b>'), knownRegion(null)]).toEqual(['DE_BERLIN', '', '']);
  });

  it('offers the installed price bases and reports the one picked', async () => {
    apiGet.mockResolvedValue(['DE_BERLIN', 'MY_OWN']);
    const onRegion = vi.fn();
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <AdvisorBar region="UK_GBP" onRegion={onRegion} provider="" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await screen.findByRole('option', { name: 'MY_OWN' });
    const values = screen.getAllByRole('option').map((o) => (o as HTMLOptionElement).value);
    expect(values).toEqual(['', 'UK_GBP', 'DE_BERLIN', 'MY_OWN']);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'DE_BERLIN' } });
    expect(onRegion).toHaveBeenCalledWith('DE_BERLIN');
    expect(regionLabel('DE_BERLIN', 'de')).toBe('Deutschland (DE_BERLIN)');
  });

  it('puts the linked question into the composer without sending it', () => {
    const onSend = vi.fn();
    render(<InputBar onSend={onSend} onClear={() => {}} hasMessages={false} isStreaming={false} suggestions={[]} prefill="steel" />);
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('steel');
    expect(onSend).not.toHaveBeenCalled();
  });
});

it('a focused entity shows as a chip that can be removed, with its own questions', () => {
  const [clear, onAsk] = [vi.fn(), vi.fn()];
  const focus = { id: 'p1', label: '03.012 Wall', clear, prompts: [{ label: 'Find a price', text: 'Find a rate' }] };
  render(<FocusBar focus={focus} disabled={false} onAsk={onAsk} />);
  expect(screen.getByText('03.012 Wall')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Find a price' }));
  expect(onAsk).toHaveBeenCalledWith('Find a rate');
  fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
  expect(clear).toHaveBeenCalled();
});
