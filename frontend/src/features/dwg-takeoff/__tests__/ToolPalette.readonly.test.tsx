// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

import { ToolPalette } from '../components/ToolPalette';

function setup(readOnlyReason?: string) {
  const onToolChange = vi.fn();
  render(
    <ToolPalette
      activeTool="select"
      onToolChange={onToolChange}
      activeColor="#ef4444"
      onColorChange={vi.fn()}
      readOnlyReason={readOnlyReason}
    />,
  );
  return onToolChange;
}

describe('ToolPalette read-only mode', () => {
  it('disables measuring, markup and calibration but keeps select and pan', () => {
    const onToolChange = setup('Only an editor can do this.');
    for (const id of ['distance', 'area', 'text_pin', 'arrow', 'count', 'calibrate']) {
      const btn = screen.getByTestId(`dwg-tool-${id}`) as HTMLButtonElement;
      expect(btn.disabled).toBe(true);
      expect(btn.title).toContain('Only an editor can do this.');
    }
    fireEvent.click(screen.getByTestId('dwg-tool-distance'));
    expect(onToolChange).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('dwg-tool-pan'));
    expect(onToolChange).toHaveBeenCalledWith('pan');
    expect((screen.getByTestId('dwg-tool-select') as HTMLButtonElement).disabled).toBe(false);
  });

  it('leaves every tool live for an editor', () => {
    const onToolChange = setup();
    const btn = screen.getByTestId('dwg-tool-distance') as HTMLButtonElement;
    expect(btn.disabled).toBe(false);
    fireEvent.click(btn);
    expect(onToolChange).toHaveBeenCalledWith('distance');
  });
});
