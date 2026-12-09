// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// @ts-nocheck
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { ScaleSuggestion } from '../components/ScaleSuggestion';
import { ScaleCheckDialog } from '../components/ScaleCheckDialog';
import { decideScale } from '../lib/scale/decide';
import { presetScale } from '../../../modules/pdf-takeoff/data/scale-helpers';

const analysis = (signals, opts = {}, regions = []) => ({ decision: decideScale(signals, opts), signals, regions });
const sig = (kind, ratio, confidence = 0.9, region) => ({ kind, ratio, confidence, region, evidence: `${kind} ${ratio}` });

describe('ScaleSuggestion', () => {
  it('two agreeing signals: badge, one click applies the preset, nothing auto-applies', () => {
    const onApply = vi.fn();
    render(<ScaleSuggestion analysis={analysis([sig('printed_note', 100), sig('dimension', 101, 0.8)])} onApply={onApply} />);
    expect(onApply).not.toHaveBeenCalled();
    expect(screen.getByTestId('scale-agree-badge').textContent).toContain('2');
    expect(screen.getByTestId('scale-suggestion-ratio').textContent).toBe('1:100');
    fireEvent.click(screen.getByTestId('scale-suggestion-use'));
    expect(onApply).toHaveBeenCalledTimes(1);
    expect(onApply.mock.calls[0][0].pixelsPerUnit).toBeCloseTo(presetScale(100).pixelsPerUnit, 6);
  });

  it('conflict lists every choice and applies only the clicked one', () => {
    const onApply = vi.fn();
    render(<ScaleSuggestion analysis={analysis([sig('printed_note', 50, 0.95), sig('dimension', 100)])} onApply={onApply} />);
    expect(screen.getByTestId('scale-suggestion').dataset.reason).toBe('conflict');
    const choices = screen.getAllByTestId('scale-choice');
    expect(choices).toHaveLength(2);
    fireEvent.click(choices[1]);
    expect(onApply.mock.calls[0][0].pixelsPerUnit).toBeCloseTo(presetScale(100).pixelsPerUnit, 6);
  });

  it('multiple views highlight the region on hover', () => {
    const onHighlight = vi.fn();
    const regions = [{ id: 'v1', bbox: [1, 2, 3, 4], areaFrac: 0.1 }, { id: 'v2', bbox: [5, 6, 7, 8], areaFrac: 0.1 }];
    render(
      <ScaleSuggestion
        analysis={analysis([sig('printed_note', 50, 0.95, 'v1'), sig('printed_note', 20, 0.95, 'v2')], {}, regions)}
        onApply={vi.fn()}
        onHighlight={onHighlight}
      />,
    );
    fireEvent.mouseEnter(screen.getAllByTestId('scale-choice')[0]);
    expect(onHighlight).toHaveBeenLastCalledWith([1, 2, 3, 4]);
    fireEvent.mouseLeave(screen.getAllByTestId('scale-choice')[0]);
    expect(onHighlight).toHaveBeenLastCalledWith(null);
  });

  it('not to scale asks with no choices and offers manual calibration', () => {
    const onManual = vi.fn();
    render(<ScaleSuggestion analysis={analysis([], { nts: true })} onApply={vi.fn()} onCalibrateManually={onManual} />);
    expect(screen.queryAllByTestId('scale-choice')).toHaveLength(0);
    fireEvent.click(screen.getByText('Calibrate manually'));
    expect(onManual).toHaveBeenCalled();
  });

  it('keep renders nothing; dismiss hides the card', () => {
    const { container, rerender } = render(<ScaleSuggestion analysis={analysis([])} onApply={vi.fn()} />);
    expect(container.innerHTML).toBe('');
    rerender(<ScaleSuggestion analysis={analysis([sig('printed_note', 100, 0.95)])} onApply={vi.fn()} />);
    fireEvent.click(screen.getByTestId('scale-suggestion-dismiss'));
    expect(screen.queryByTestId('scale-suggestion')).toBeNull();
  });
});

describe('ScaleCheckDialog', () => {
  const base = { pixelDistance: 1000, pixelsPerMeter: 100 }; // spans 10 m

  it('shows the live percent error and corrects on request', () => {
    const onApply = vi.fn();
    render(<ScaleCheckDialog {...base} onApplyCorrection={onApply} onClose={vi.fn()} />);
    expect(screen.getByTestId('scale-check-apply').disabled).toBe(true);
    fireEvent.change(screen.getByTestId('scale-check-input'), { target: { value: '10.2' } });
    expect(screen.getByTestId('scale-check-error').textContent).toContain('1.96');
    fireEvent.click(screen.getByTestId('scale-check-apply'));
    expect(onApply.mock.calls[0][0].pixelsPerUnit).toBeCloseTo(1000 / 10.2, 6);
  });

  it('a match cannot be "corrected"; a typed unit overrides the selector', () => {
    render(<ScaleCheckDialog {...base} onApplyCorrection={vi.fn()} onClose={vi.fn()} />);
    fireEvent.change(screen.getByTestId('scale-check-input'), { target: { value: '10000 mm' } });
    expect(screen.getByTestId('scale-check-result').textContent).toContain('Scale matches');
    expect(screen.getByTestId('scale-check-apply').disabled).toBe(true);
  });
});
