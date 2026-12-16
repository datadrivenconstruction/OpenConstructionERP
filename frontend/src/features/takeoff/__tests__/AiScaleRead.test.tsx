// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// @ts-nocheck
import { describe, it, expect, vi, afterEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AiScaleRead } from '../components/AiScaleRead';
import { ScaleAutoDetect } from '../components/ScaleAutoDetect';
import { takeoffApi } from '../api';
import { presetScale } from '../../../modules/pdf-takeoff/data/scale-helpers';

const wrap = (ui) => render(<MemoryRouter>{ui}</MemoryRouter>);
const base = { best: null, candidates: [], source: 'text_layer' };

afterEach(() => vi.restoreAllMocks());

describe('AiScaleRead', () => {
  it('asks the server only on a click, for the open page, with ai=true', async () => {
    const spy = vi.spyOn(takeoffApi, 'detectScale').mockResolvedValue({
      ...base,
      decision: {
        decision: 'ask',
        reason: 'low_confidence',
        choices: [{ ratio: 96, label: '1:96', confidence: 0.7, kinds: ['ai_vision'], pages: [3] }],
      },
      vision: { ratio: 96, cached: false },
      notes: [],
    });
    const onApply = vi.fn();
    wrap(<AiScaleRead documentId="d1" pageNumber={3} onApply={onApply} />);
    expect(spy).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('ai-scale-run'));
    await screen.findByTestId('ai-scale-found');
    expect(spy).toHaveBeenCalledWith('d1', { page: 3, ai: true });
    expect(screen.getByTestId('ai-scale-found').textContent).toContain('ai_vision');
    expect(onApply).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('ai-scale-use'));
    expect(onApply.mock.calls[0][0].pixelsPerUnit).toBeCloseTo(presetScale(96).pixelsPerUnit, 6);
  });

  it('shows the missing-provider state with a link to AI settings', async () => {
    vi.spyOn(takeoffApi, 'detectScale').mockResolvedValue({ ...base, notes: ['no_ai_provider'] });
    wrap(<AiScaleRead documentId="d1" pageNumber={1} onApply={vi.fn()} />);
    fireEvent.click(screen.getByTestId('ai-scale-run'));
    const link = await screen.findByTestId('ai-scale-settings-link');
    expect(link.getAttribute('href')).toContain('/settings');
    expect(screen.queryByTestId('ai-scale-run')).toBeNull();
  });

  it('says so when the spending cap is reached', async () => {
    vi.spyOn(takeoffApi, 'detectScale').mockResolvedValue({ ...base, notes: ['cost_cap'] });
    wrap(<AiScaleRead documentId="d1" pageNumber={1} onApply={vi.fn()} />);
    fireEvent.click(screen.getByTestId('ai-scale-run'));
    expect((await screen.findByTestId('ai-scale-message')).textContent).toMatch(/limit/i);
  });
});

describe('ScaleAutoDetect offers the AI read only when the sheet found nothing confident', () => {
  it('offers it when the client analysis is empty', () => {
    wrap(<ScaleAutoDetect documentId="d1" pageNumber={1} onApply={vi.fn()} analysis={null} />);
    expect(screen.getByTestId('ai-scale-run')).toBeTruthy();
  });

  it('hides it when the client analysis is confident', () => {
    const analysis = {
      decision: { decision: 'apply', reason: 'agree', ratio: 100, label: '1:100', confidence: 0.95, agreeing: [], choices: [], nts: false },
      signals: [],
      regions: [],
    };
    wrap(<ScaleAutoDetect documentId="d1" pageNumber={1} onApply={vi.fn()} analysis={analysis} />);
    expect(screen.queryByTestId('ai-scale-run')).toBeNull();
  });
});

describe('ScaleAutoDetect falls back to the server read for the open page', () => {
  const unsure = {
    decision: { decision: 'ask', reason: 'none', ratio: null, label: null, confidence: 0, agreeing: [], choices: [], nts: false },
    signals: [],
    regions: [],
  };
  const titleBlock = {
    ...base,
    decision: {
      decision: 'ask',
      reason: 'per_page',
      choices: [{ ratio: 48, label: '1/4" = 1\'-0"', confidence: 0.9, kinds: ['printed_note'], pages: [2], evidence: ['1/4"=1\'-0"'] }],
    },
  };

  it('offers the per-page server choice when the sheet analysis is not confident', async () => {
    const spy = vi.spyOn(takeoffApi, 'detectScale').mockResolvedValue(titleBlock);
    const onApply = vi.fn();
    wrap(<ScaleAutoDetect documentId="d1" pageNumber={2} onApply={onApply} analysis={unsure} />);
    fireEvent.click(await screen.findByTestId('scale-autodetect-use'));
    expect(spy).toHaveBeenCalledWith('d1');
    expect(onApply.mock.calls[0][0].pixelsPerUnit).toBeCloseTo(presetScale(48).pixelsPerUnit, 6);
    expect(screen.getByTestId('ai-scale-message').textContent).toMatch(/Read the scale/);
  });

  it('does not offer a choice printed on another page', async () => {
    vi.spyOn(takeoffApi, 'detectScale').mockResolvedValue(titleBlock);
    wrap(<ScaleAutoDetect documentId="d1" pageNumber={3} onApply={vi.fn()} analysis={unsure} />);
    await screen.findByTestId('ai-scale-run');
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByTestId('scale-autodetect-use')).toBeNull();
  });

  it('paints no second AI strip while the toolbar strip is open', () => {
    vi.spyOn(takeoffApi, 'detectScale').mockReturnValue(new Promise(() => {}));
    wrap(<ScaleAutoDetect documentId="d1" pageNumber={1} onApply={vi.fn()} analysis={unsure} hideAiRead />);
    expect(screen.queryByTestId('ai-scale-run')).toBeNull();
  });

  it('takes an idle hint for the toolbar strip', () => {
    wrap(<AiScaleRead documentId="d1" pageNumber={1} onApply={vi.fn()} idleHint="Read the scale on this page with AI" />);
    expect(screen.getByTestId('ai-scale-message').textContent).toBe('Read the scale on this page with AI');
  });
});
