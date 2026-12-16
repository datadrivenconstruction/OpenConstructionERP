// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Tests for the self-contained scale auto-detect widget:
 *   1. While the detect request is in flight the widget paints nothing.
 *   2. When a scale is found it shows "Detected scale: 1:100" + evidence and a
 *      "Use this" button that calls onApply with the canonical preset scale.
 *   3. A candidate on the current page is preferred over the document-wide best.
 *   4. A null best paints nothing (quiet, never blocks the host).
 *   5. A fetch error paints nothing and never throws.
 *   6. A disabled module (null response) paints nothing.
 *
 * Cases 1, 4, 5 and 6 used to assert a "checking" line and a "no scale
 * detected" line. Issue #387 removed both: neither offered an action, and
 * together they held a strip under the toolbar on every uncalibrated page.
 * The tests kept looking for the deleted markers and had been failing since,
 * which is the more expensive half of that change - a red suite stops being
 * read. They now assert the behaviour the component actually has.
 */

// @ts-nocheck
import { describe, it, expect, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ScaleAutoDetect } from '../components/ScaleAutoDetect';
import { takeoffApi } from '../api';
import { presetScale } from '../../../modules/pdf-takeoff/data/scale-helpers';

function candidate(over = {}) {
  return {
    ratio: 100,
    label: '1:100',
    confidence: 0.95,
    page: 1,
    evidence: 'SCALE 1:100',
    source: 'ratio',
    detail: {},
    ...over,
  };
}

describe('ScaleAutoDetect', () => {
  it('renders nothing while detection is in flight', () => {
    vi.spyOn(takeoffApi, 'detectScale').mockReturnValue(new Promise(() => {}));
    const { container } = render(<ScaleAutoDetect documentId="doc-1" pageNumber={1} onApply={vi.fn()} />);
    // Issue #387 removed the "checking" line: a state that offers no action
    // was holding a strip under the toolbar on every uncalibrated page. The
    // assertion is on the whole container rather than one testid so that
    // bringing any placeholder back is caught, whatever it is called.
    expect(container.innerHTML).toBe('');
  });

  it('shows the detected scale and applies the canonical preset on click', async () => {
    const onApply = vi.fn();
    vi.spyOn(takeoffApi, 'detectScale').mockResolvedValue({
      best: candidate(),
      candidates: [candidate()],
      source: 'text_layer',
    });
    render(<ScaleAutoDetect documentId="doc-1" pageNumber={1} onApply={onApply} />);

    const useBtn = await screen.findByTestId('scale-autodetect-use');
    expect(screen.getByTestId('scale-autodetect-found').textContent).toContain('1:100');
    expect(screen.getByTestId('scale-autodetect-evidence').textContent).toContain('SCALE 1:100');

    fireEvent.click(useBtn);
    expect(onApply).toHaveBeenCalledTimes(1);
    const scale = onApply.mock.calls[0][0];
    expect(scale.pixelsPerUnit).toBeCloseTo(presetScale(100).pixelsPerUnit, 6);
    expect(scale.unitLabel).toBe('m');
    expect(scale.invalid).toBeFalsy();
  });

  it('prefers a candidate on the current page over the document-wide best', async () => {
    const onApply = vi.fn();
    vi.spyOn(takeoffApi, 'detectScale').mockResolvedValue({
      best: candidate({ ratio: 100, label: '1:100', page: 1 }),
      candidates: [
        candidate({ ratio: 100, label: '1:100', page: 1 }),
        candidate({ ratio: 20, label: '1:20', page: 3, evidence: 'SCALE 1:20' }),
      ],
      source: 'text_layer',
    });
    render(<ScaleAutoDetect documentId="doc-1" pageNumber={3} onApply={onApply} />);

    await screen.findByTestId('scale-autodetect-use');
    expect(screen.getByTestId('scale-autodetect-found').textContent).toContain('1:20');
    fireEvent.click(screen.getByTestId('scale-autodetect-use'));
    const scale = onApply.mock.calls[0][0];
    expect(scale.pixelsPerUnit).toBeCloseTo(presetScale(20).pixelsPerUnit, 6);
  });

  it('offers the printed scale a decision choice lists for this page', async () => {
    const onApply = vi.fn();
    vi.spyOn(takeoffApi, 'detectScale').mockResolvedValue({
      best: candidate({ ratio: 48, label: '1:48', page: 1 }),
      candidates: [candidate({ ratio: 48, label: '1:48', page: 1 })],
      source: 'text_layer',
      decision: {
        decision: 'ask',
        reason: 'sheets disagree',
        choices: [
          { ratio: 48, label: '1:48', confidence: 0.9, pages: [1] },
          { ratio: 96, label: '1/8" = 1\'-0"', confidence: 0.8, pages: [4, 5], evidence: ['SCALE: 1/8" = 1\'-0"'] },
        ],
      },
    });
    render(<ScaleAutoDetect documentId="doc-1" pageNumber={5} onApply={onApply} />);

    await screen.findByTestId('scale-autodetect-use');
    expect(screen.getByTestId('scale-autodetect-found').textContent).toContain('1/8');
    fireEvent.click(screen.getByTestId('scale-autodetect-use'));
    expect(onApply.mock.calls[0][0].pixelsPerUnit).toBeCloseTo(presetScale(96).pixelsPerUnit, 6);
  });

  /** Settle the detect promise and whatever state it sets.
   *
   *  An empty result paints nothing both before and after the request
   *  resolves, so asserting on an unsettled component would pass for the
   *  wrong reason. Waiting for the call and then flushing the microtask the
   *  resolution schedules is what makes these assertions about the finished
   *  state rather than about a component that has not answered yet.
   */
  async function settle(spy) {
    await waitFor(() => expect(spy).toHaveBeenCalled());
    await act(async () => {
      await Promise.resolve();
    });
  }

  it('paints nothing when no scale is detected', async () => {
    const spy = vi.spyOn(takeoffApi, 'detectScale').mockResolvedValue({
      best: null,
      candidates: [],
      source: 'text_layer',
    });
    const { container } = render(<ScaleAutoDetect documentId="doc-1" onApply={vi.fn()} />);
    await settle(spy);
    expect(container.innerHTML).toBe('');
    expect(screen.queryByTestId('scale-autodetect-found')).toBeNull();
  });

  it('swallows a detection failure instead of surfacing it', async () => {
    // Auto-detect is a convenience beside the manual calibration control. A
    // failed probe must not throw into the host or leave an error strip where
    // the user is trying to work.
    const spy = vi.spyOn(takeoffApi, 'detectScale').mockRejectedValue(new Error('network'));
    const { container } = render(<ScaleAutoDetect documentId="doc-1" onApply={vi.fn()} />);
    await settle(spy);
    expect(container.innerHTML).toBe('');
  });

  it('paints nothing when the module is disabled (null response)', async () => {
    const spy = vi.spyOn(takeoffApi, 'detectScale').mockResolvedValue(null);
    const { container } = render(<ScaleAutoDetect documentId="doc-1" onApply={vi.fn()} />);
    await settle(spy);
    expect(container.innerHTML).toBe('');
  });

  it('does not call onApply for an invalid detected ratio', async () => {
    const onApply = vi.fn();
    // ratio 0 -> presetScale returns an invalid config; the widget must refuse.
    vi.spyOn(takeoffApi, 'detectScale').mockResolvedValue({
      best: candidate({ ratio: 0, label: '1:0' }),
      candidates: [candidate({ ratio: 0, label: '1:0' })],
      source: 'text_layer',
    });
    render(<ScaleAutoDetect documentId="doc-1" onApply={onApply} />);
    const useBtn = await screen.findByTestId('scale-autodetect-use');
    fireEvent.click(useBtn);
    expect(onApply).not.toHaveBeenCalled();
  });
});
