// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useEffect, useRef, type RefObject } from 'react';

/**
 * What the top bar gives up as it gets narrower next to the docked chat, in
 * order, each with the bar width (at 16 px text) below which it goes:
 * `extras` the items shown from `2xl` only and the wide search, `search` the
 * search box for its icon, `pack` the middle column, `title` the page title
 * (the project switcher stays), `mini` what a phone-width bar hides too.
 */
const STEPS: readonly [name: string, below: number][] = [
  ['extras', 1380],
  ['search', 1120],
  ['pack', 1020],
  ['title', 840],
  ['mini', 700],
];

/** The steps a bar of this width takes, as the space separated `data-fit` value. */
export function headerFit(width: number, rootFontPx = 16): string {
  const w = (width * 16) / (rootFontPx || 16);
  return STEPS.filter(([, below]) => w < below)
    .map(([name]) => name)
    .join(' ');
}

/**
 * Keeps `data-fit` on the bar while the docked chat pads the app shell. The
 * bar's breakpoints read the viewport, which does not shrink with the dock;
 * without a dock the attribute is absent and the breakpoints alone decide.
 */
export function useHeaderFit(): RefObject<HTMLElement> {
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(() => {
      const shell = el.closest('.oe-ai-dock-shell');
      // The padding itself, so the steps also hold while the dock slides out.
      const dock = shell ? Number.parseFloat(getComputedStyle(shell).paddingInlineEnd) || 0 : 0;
      const width = el.getBoundingClientRect().width;
      const rootFontPx = Number.parseFloat(getComputedStyle(document.documentElement).fontSize);
      const fit = dock > 0 && width > 0 ? headerFit(width, rootFontPx) : '';
      if (fit) el.dataset.fit = fit;
      else delete el.dataset.fit;
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return ref;
}
