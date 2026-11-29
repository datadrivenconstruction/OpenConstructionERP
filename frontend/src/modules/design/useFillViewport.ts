// Design module (ERP side of the design editor link).
import { useLayoutEffect, useState, type RefObject } from 'react';

/** Below md the app shows a fixed bottom navigation bar of this height. */
const BOTTOM_NAV = 64;
const MIN_HEIGHT = 420;

/** Height that fills the viewport from wherever the element starts, so banners above it never push the canvas off. */
export function fillHeight(top: number, viewportHeight: number, viewportWidth: number): number {
  const bottomNav = viewportWidth < 768 ? BOTTOM_NAV : 0;
  return Math.max(MIN_HEIGHT, Math.floor(viewportHeight - top - bottomNav));
}

/** The workspace takes every remaining pixel below the app header; re-measured on resize and layout changes. */
export function useFillViewport(ref: RefObject<HTMLElement | null>): string {
  const [height, setHeight] = useState('calc(100dvh - 56px)');
  useLayoutEffect(() => {
    const measure = () => {
      const el = ref.current;
      if (!el) return;
      const top = el.getBoundingClientRect().top + window.scrollY;
      setHeight(`${fillHeight(top, window.innerHeight, window.innerWidth)}px`);
    };
    measure();
    window.addEventListener('resize', measure);
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measure) : null;
    ro?.observe(document.body);
    return () => {
      window.removeEventListener('resize', measure);
      ro?.disconnect();
    };
  }, [ref]);
  return height;
}
