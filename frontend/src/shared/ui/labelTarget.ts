// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Field wrappers render a <label> above their child control. Without an id to
// point at, that label names nothing and the control has no accessible name.

import { Children, cloneElement, isValidElement, type ReactElement, type ReactNode } from 'react';

/**
 * The first child, when it is a control that takes an `id` a label can point at:
 * a native input, select or textarea, or one of `extraTypes` known to forward `id`.
 * Uses the same indexing as `Children.map`, so index 0 here is index 0 there.
 */
export function labelTargetOf(children: ReactNode, extraTypes: readonly unknown[] = []): ReactElement | null {
  let first: ReactNode = null;
  Children.forEach(children, (child, idx) => {
    if (idx === 0) first = child;
  });
  if (!isValidElement(first)) return null;
  const { type } = first as ReactElement;
  return type === 'input' || type === 'select' || type === 'textarea' || extraTypes.includes(type)
    ? (first as ReactElement)
    : null;
}

/**
 * Gives the first child control an id (keeping one it already has) and returns
 * the id a label should use in `htmlFor`, or undefined when there is no such control.
 */
export function withLabelTarget(
  children: ReactNode,
  fallbackId: string,
  extraTypes: readonly unknown[] = [],
): { children: ReactNode; htmlFor: string | undefined } {
  const target = labelTargetOf(children, extraTypes);
  if (!target) return { children, htmlFor: undefined };
  const ownId = (target.props as { id?: string }).id;
  if (ownId) return { children, htmlFor: ownId };
  return {
    children: Children.map(children, (child, idx) =>
      idx === 0 && isValidElement(child)
        ? cloneElement(child as ReactElement<{ id?: string }>, { id: fallbackId })
        : child,
    ),
    htmlFor: fallbackId,
  };
}
