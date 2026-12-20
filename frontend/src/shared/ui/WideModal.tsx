// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// WideModal — shared modal component for forms with many fields.
//
// Why it exists: a recurring complaint across the recently-added
// modules (Service / Resources / Procurement / Portal / Schedule
// Advanced / HSE Advanced / BI Dashboards / ...) was that create/edit
// modals were uniformly clamped at ~max-w-lg (32rem). Forms with 6-12
// fields were squeezing labels onto a single column, leaving 2/3 of the
// viewport empty, and forcing users to scroll. The result was UX that
// looked unfinished and made multi-field inputs hard to scan.
//
// WideModal fixes that with:
//   * size variants `sm / md / lg / xl / 2xl / full` mapped to
//     `max-w-md … max-w-7xl`, so a contract form can comfortably show
//     two- or three-column grids while a confirmation can stay compact.
//   * a `<WideModalSection>` helper that renders a heading + grid wrapper
//     so callers do not need to know which Tailwind classes form a
//     `grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3` layout.
//   * built-in Escape + backdrop-click handling, body-scroll lock and
//     focus trap (same pattern as ConfirmDialog) so callers do not
//     have to re-implement the dialog plumbing.
//   * a sticky footer slot so primary/secondary CTAs never scroll out
//     of view when the form gets long.
//
// Accessibility: role="dialog", aria-modal, aria-labelledby pointed at
// the heading. Initial focus is moved into the first focusable form
// element; Escape and backdrop click both call onClose.

import {
  Children,
  cloneElement,
  isValidElement,
  useEffect,
  useId,
  useRef,
  type ReactElement,
} from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import clsx from 'clsx';
import { useTranslation } from 'react-i18next';

import { useFocusTrap } from '@/shared/hooks/useFocusTrap';
import { Input } from './Input';

export type WideModalSize = 'sm' | 'md' | 'lg' | 'xl' | '2xl' | 'full';

const SIZE_CLASSES: Record<WideModalSize, string> = {
  sm: 'max-w-md',
  md: 'max-w-2xl',
  lg: 'max-w-3xl',
  xl: 'max-w-5xl',
  '2xl': 'max-w-6xl',
  full: 'max-w-[min(1280px,calc(100vw-2rem))]',
};

export interface WideModalProps {
  open: boolean;
  onClose: () => void;

  // Opt-in: CSS selector of the element that takes initial focus (e.g. the
  // Cancel button of a destructive confirm). Default keeps first-focusable.
  initialFocusSelector?: string;
  title: string;
  /** Optional descriptive subtitle rendered under the title. */
  subtitle?: React.ReactNode;
  /** Maximum width preset — defaults to `lg` (~768px). */
  size?: WideModalSize;
  /** Form body. Use <WideModalSection> for grouped fields. */
  children: React.ReactNode;
  /** Sticky footer — typically a pair of buttons (Cancel / Submit). */
  footer?: React.ReactNode;
  /**
   * Lock close-on-backdrop / Escape (e.g. while a submit is in flight
   * so users do not accidentally dismiss a pending request).
   */
  busy?: boolean;
  /** Hide the close (X) icon — rare; default false. */
  hideCloseButton?: boolean;
  /** Extra class names appended to the panel root. */
  className?: string;
  /**
   * Optional hook for end-to-end tests, set as data-testid on the dialog root.
   * Field-level testids inside a modal are cheap to add and get added; the one
   * on the container is the one that says "the modal is open", and there was no
   * way to set it, so specs asserted on a testid that could not exist.
   */
  testId?: string;
}

export function WideModal({
  open,
  onClose,
  initialFocusSelector,
  title,
  subtitle,
  size = 'lg',
  children,
  footer,
  busy = false,
  hideCloseButton = false,
  className,
  testId,
}: WideModalProps) {
  const { t } = useTranslation();
  const panelRef = useRef<HTMLDivElement>(null);
  const headingId = useId();
  const subtitleId = useId();

  // Escape closes the modal (unless busy).
  useEffect(() => {
    if (!open) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) {
        e.preventDefault();
        e.stopPropagation();
        onClose();
      }
    };
    document.addEventListener('keydown', handler, { capture: true });
    return () => document.removeEventListener('keydown', handler, { capture: true });
  }, [open, onClose, busy]);

  // Lock body scroll while open; restore previous overflow on unmount.
  useEffect(() => {
    if (!open) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = previous;
    };
  }, [open]);

  // Move initial focus into the first focusable element inside the
  // panel — typically the first <input>. This matches modal a11y
  // expectations and saves callers one useRef + autoFocus dance.
  useEffect(() => {
    if (!open) return;
    const node = panelRef.current;
    if (!node) return;
    const preferred = initialFocusSelector
      ? node.querySelector<HTMLElement>(initialFocusSelector)
      : null;
    if (preferred) {
      preferred.focus();
      return;
    }
    const focusable = node.querySelector<HTMLElement>(
      'input:not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled])',
    );
    focusable?.focus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // Trap Tab inside the panel and restore focus to the triggering
  // element when the modal closes (covers Escape, backdrop click and
  // explicit close-button). The earlier source comment claimed a trap
  // existed but the implementation was missing — Round 2 Wave D audit.
  useFocusTrap(panelRef, open);

  if (!open) return null;

  const handleBackdrop = (e: React.MouseEvent) => {
    if (busy) return;
    if (e.target === e.currentTarget) onClose();
  };

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      data-testid={testId}
      aria-labelledby={headingId}
      aria-describedby={subtitle ? subtitleId : undefined}
      onMouseDown={handleBackdrop}
      className="fixed inset-0 z-modal flex items-end sm:items-start justify-center overflow-y-auto bg-black/50 backdrop-blur-[2px] sm:py-8 sm:px-4"
    >
      <div
        ref={panelRef}
        className={clsx(
          'relative w-full mx-auto mt-auto sm:my-auto',
          SIZE_CLASSES[size],
          // 390 px: bottom sheet; sm and up: centred dialog.
          'rounded-t-2xl sm:rounded-2xl border border-border-light shadow-xl',
          'bg-surface-elevated',
          'animate-slide-up sm:animate-scale-in',
          'flex flex-col max-h-[92dvh] sm:max-h-[calc(100dvh-4rem)]',
          className,
        )}
        // Stop propagation so click inside the panel does not bubble up
        // to the backdrop close handler.
        onMouseDown={(e) => e.stopPropagation()}
        // And to any handler outside this modal. The portal moves the DOM node
        // to the end of <body>, but React still routes events to the React
        // parent, so a caller that renders <WideModal> inside its own
        // close-on-click overlay would otherwise see every click in here as a
        // click on its overlay and tear the modal down mid-interaction. What
        // happens inside a modal is the modal's business.
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div aria-hidden="true" className="mx-auto mt-2 -mb-1 h-1 w-9 shrink-0 rounded-full bg-border sm:hidden" />
        <header className="flex items-start justify-between gap-3 px-5 py-3.5 border-b border-border-light">
          <div className="min-w-0">
            <h2
              id={headingId}
              className="text-base font-semibold text-content-primary truncate"
            >
              {title}
            </h2>
            {subtitle && (
              <p
                id={subtitleId}
                className="mt-0.5 text-sm text-content-secondary leading-snug"
              >
                {subtitle}
              </p>
            )}
          </div>
          {!hideCloseButton && (
            <button
              type="button"
              onClick={() => !busy && onClose()}
              disabled={busy}
              aria-label={t('common.close', { defaultValue: 'Close' })}
              className={clsx(
                'shrink-0 -mt-0.5 -mr-1.5 inline-flex h-8 w-8 items-center justify-center rounded-lg',
                'text-content-secondary hover:text-content-primary',
                'hover:bg-surface-secondary',
                'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue',
                'disabled:opacity-40 disabled:pointer-events-none transition-colors',
              )}
            >
              <X size={16} />
            </button>
          )}
        </header>

        {/* Scrollable body */}
        <div className="flex-1 overflow-y-auto px-5 py-4">{children}</div>

        {/* Sticky footer */}
        {footer && (
          <footer className="shrink-0 px-5 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] border-t border-border-light bg-surface-secondary/40 sm:rounded-b-2xl flex flex-wrap items-center justify-end gap-2">
            {footer}
          </footer>
        )}
      </div>
    </div>,
    document.body,
  );
}

// ── Section helper ──────────────────────────────────────────────────
//
// Renders a labelled group of form fields inside a responsive grid.
// Most callers want `columns={2}` for desktop with single-column fall
// back on mobile; pass `columns={3}` for very dense layouts (e.g.
// procurement line items).

export interface WideModalSectionProps {
  /** Record id; inline validation marks this section when the record has findings. */
  checkRef?: string;
  /** Section heading (rendered as <h3>). */
  title?: string;
  /** Optional helper copy under the heading. */
  description?: string;
  /** Grid columns at >= sm breakpoint. */
  columns?: 1 | 2 | 3;
  children: React.ReactNode;
  className?: string;
}

const COLUMN_CLASSES: Record<1 | 2 | 3, string> = {
  1: 'grid-cols-1',
  2: 'grid-cols-1 sm:grid-cols-2',
  3: 'grid-cols-1 sm:grid-cols-2 lg:grid-cols-3',
};

export function WideModalSection({
  title,
  description,
  columns = 2,
  children,
  className,
  checkRef,
}: WideModalSectionProps) {
  return (
    <section className={clsx('mb-5 last:mb-0', className)} data-check-ref={checkRef || undefined}>
      {title && (
        <h3 className="text-sm font-semibold text-content-primary mb-1">
          {title}
        </h3>
      )}
      {description && (
        <p className="text-xs text-content-secondary mb-3 leading-relaxed">
          {description}
        </p>
      )}
      <div className={clsx('grid gap-x-4 gap-y-3', COLUMN_CLASSES[columns])}>
        {children}
      </div>
    </section>
  );
}

// ── Field wrapper ───────────────────────────────────────────────────
//
// Most form fields share the same structure: <label> + <input/select>
// + optional hint + optional error. <WideModalField> abstracts that so
// callers do not re-implement the same JSX in every modal.

export interface WideModalFieldProps {
  /** Field label. Omit for label-less fields such as inline info/hint rows. */
  label?: string;
  /** Visible "*" + aria-required on the label. */
  required?: boolean;
  /** Lighter helper text below the input. */
  hint?: string;
  /** Validation error text — overrides hint when set. */
  error?: string;
  /** Span across multiple grid columns (1-3). */
  span?: 1 | 2 | 3;
  children: React.ReactNode;
  className?: string;
  /** Optional htmlFor target — wire to the wrapped input id. */
  htmlFor?: string;
}

const SPAN_CLASSES: Record<1 | 2 | 3, string> = {
  1: 'sm:col-span-1',
  2: 'sm:col-span-2',
  3: 'sm:col-span-2 lg:col-span-3',
};

export function WideModalField({
  label,
  required = false,
  hint,
  error,
  span = 1,
  children,
  className,
  htmlFor,
}: WideModalFieldProps) {
  // A11y: when `required` is set we want the inner form control to also
  // expose aria-required to assistive tech (a screen reader only reads
  // the wrapper's "*" if it can associate it with the field — which the
  // visual asterisk alone does not do, per WCAG 3.3.2). We clone the
  // first valid React-element child and inject aria-required="true" so
  // every call site picks this up automatically, without a per-form
  // change. If the child is a Fragment, plain text, or already declares
  // aria-required, we leave it untouched.
  //
  // When `error` is set, the first child also receives `aria-invalid`
  // and a red border class so the field visually matches the error text
  // below it — even when the child is a raw <input> or <select> rather
  // than the <Input> component (which handles error styling internally).
  const hasError = Boolean(error);
  const autoId = useId();
  const messageId = `${autoId}-msg`;
  const hasMessage = Boolean(error || hint);
  // Without htmlFor the <label> named nothing, so raw controls had no accessible
  // name. Native controls and the shared Input forward `id`; anything else is left alone.
  const first = Children.toArray(children)[0];
  const firstProps =
    isValidElement(first) ? (first.props as Record<string, unknown>) : null;
  const associable =
    firstProps !== null &&
    isValidElement(first) &&
    (first.type === 'input' ||
      first.type === 'select' ||
      first.type === 'textarea' ||
      first.type === Input);
  const controlId =
    htmlFor ??
    (associable ? ((firstProps?.id as string | undefined) ?? autoId) : undefined);
  const needsClone = required || hasError || associable;
  const enhancedChildren = needsClone
    ? Children.map(children, (child, idx) => {
        if (idx !== 0) return child;
        if (!isValidElement(child)) return child;
        const childProps = child.props as Record<string, unknown>;
        const extra: Record<string, unknown> = {};
        if (associable && !htmlFor && childProps.id === undefined) {
          extra.id = controlId;
        }
        if (
          associable &&
          hasMessage &&
          child.type !== Input &&
          childProps['aria-describedby'] === undefined
        ) {
          extra['aria-describedby'] = messageId;
        }
        if (required && childProps['aria-required'] === undefined) {
          extra['aria-required'] = true;
        }
        if (hasError) {
          extra['aria-invalid'] = true;
          // Inject a red border on raw inputs/selects. The <Input> component
          // handles its own error styling via the `error` prop, so we only
          // add the class when the child does not already carry it.
          const existing = typeof childProps.className === 'string' ? childProps.className : '';
          if (!existing.includes('border-semantic-error')) {
            extra.className = existing
              ? `${existing} border-semantic-error focus:ring-semantic-error/30`
              : 'border-semantic-error focus:ring-semantic-error/30';
          }
        }
        if (Object.keys(extra).length === 0) return child;
        return cloneElement(child as ReactElement<Record<string, unknown>>, extra);
      })
    : children;

  return (
    <div className={clsx('flex flex-col', SPAN_CLASSES[span], className)}>
      {label && (
        <label
          htmlFor={controlId}
          className="text-xs font-medium text-content-primary mb-1 flex items-center gap-1"
        >
          {label}
          {required && (
            <span aria-hidden="true" className="text-semantic-error">
              *
            </span>
          )}
        </label>
      )}
      {enhancedChildren}
      {error ? (
        <p id={messageId} className="mt-1 text-xs text-semantic-error">
          {error}
        </p>
      ) : hint ? (
        <p id={messageId} className="mt-1 text-xs text-content-secondary">
          {hint}
        </p>
      ) : null}
    </div>
  );
}
