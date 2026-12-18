// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { headerFit, useHeaderFit } from './useHeaderFit';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('headerFit', () => {
  it('gives up the extras first, then the search box, then the rest', () => {
    expect(headerFit(1400)).toBe('');
    expect(headerFit(1200)).toBe('extras');
    expect(headerFit(1060)).toBe('extras search');
    expect(headerFit(940)).toBe('extras search pack');
    expect(headerFit(800)).toBe('extras search pack title');
    expect(headerFit(560)).toBe('extras search pack title mini');
  });

  it('counts a larger text size as a narrower bar', () => {
    expect(headerFit(1500, 20)).toBe('extras');
  });
});

describe('useHeaderFit', () => {
  function Bar({ dock }: { dock: number }) {
    const ref = useHeaderFit();
    return (
      <div className="oe-ai-dock-shell" style={{ paddingInlineEnd: `${dock}px` }}>
        <header ref={ref} data-testid="bar" />
      </div>
    );
  }

  it('marks the bar only while a dock takes room', () => {
    let fire: () => void = () => {};
    vi.stubGlobal('ResizeObserver', class {
      constructor(cb: () => void) { fire = cb; }
      observe() { fire(); }
      disconnect() {}
    });
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({ width: 940 } as DOMRect);
    // jsdom does not resolve the logical padding.
    let dock = '0px';
    const real = window.getComputedStyle.bind(window);
    vi.spyOn(window, 'getComputedStyle').mockImplementation((el) =>
      el.classList.contains('oe-ai-dock-shell') ? ({ paddingInlineEnd: dock } as CSSStyleDeclaration) : real(el),
    );
    render(<Bar dock={0} />);
    expect(screen.getByTestId('bar').dataset.fit).toBeUndefined();
    dock = '440px';
    fire();
    expect(screen.getByTestId('bar').dataset.fit).toBe('extras search pack');
    dock = '0px';
    fire();
    expect(screen.getByTestId('bar').dataset.fit).toBeUndefined();
    vi.restoreAllMocks();
  });
});
