// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction

import { useCallback, useEffect, useRef, useState } from 'react';

const OVERSCAN = 6;
/** Used until the box is measured, and where there is no layout at all (tests). */
const FALLBACK_HEIGHT = 600;

/** Render only the rows on screen of a list whose rows all have one height. */
export function useWindowedRows<T extends HTMLElement>(count: number, rowHeight: number) {
  const ref = useRef<T>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [height, setHeight] = useState(FALLBACK_HEIGHT);

  useEffect(() => {
    const box = ref.current;
    if (!box) return;
    const measure = () => setHeight(box.clientHeight || FALLBACK_HEIGHT);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    return () => observer.disconnect();
  }, []);

  const scrollToRow = useCallback(
    (row: number) => {
      const box = ref.current;
      if (!box) return;
      const top = row * rowHeight;
      const visible = box.clientHeight || FALLBACK_HEIGHT;
      if (top < box.scrollTop) box.scrollTop = top;
      else if (top + rowHeight > box.scrollTop + visible) box.scrollTop = top + rowHeight - visible;
      setScrollTop(box.scrollTop);
    },
    [rowHeight],
  );

  // A list that got shorter leaves the old scroll position behind its end.
  const top = Math.min(scrollTop, Math.max(count * rowHeight - height, 0));
  const start = Math.max(Math.floor(top / rowHeight) - OVERSCAN, 0);
  const end = Math.min(Math.ceil((top + height) / rowHeight) + OVERSCAN, count);
  const onScroll = useCallback(() => setScrollTop(ref.current?.scrollTop ?? 0), []);
  return { ref, start, end, onScroll, scrollToRow, totalHeight: count * rowHeight };
}
