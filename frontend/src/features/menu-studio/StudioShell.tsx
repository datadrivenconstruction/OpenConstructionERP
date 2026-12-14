// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The large dialog of Quick setup and Menu Studio: one fixed frame (header,
// scrolling body, footer) so steps change inside it without the frame jumping.

import { useEffect, useId, useRef, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { SlidersHorizontal, X } from 'lucide-react';
import { useFocusTrap } from '@/shared/hooks/useFocusTrap';

export interface StudioShellProps {
  title: string;
  subtitle?: string;
  /** Middle of the header (the stepper). */
  center?: ReactNode;
  /** Right of the header, before the close button (Quick | Advanced). */
  actions?: ReactNode;
  footer?: ReactNode;
  onClose?: () => void;
  children: ReactNode;
  testId?: string;
}

export function StudioShell({ title, subtitle, center, actions, footer, onClose, children, testId }: StudioShellProps) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();
  useFocusTrap(ref, true);

  useEffect(() => {
    if (!onClose) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.defaultPrevented) onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  useEffect(() => {
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = prev;
    };
  }, []);

  return createPortal(
    <div className="fixed inset-0 z-modal flex items-center justify-center bg-black/40 p-3 backdrop-blur-[2px] sm:p-6">
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        data-testid={testId}
        className="flex h-[min(860px,calc(100vh-1.5rem))] w-full max-w-[1240px] flex-col overflow-hidden rounded-2xl border border-border-light bg-surface-secondary shadow-xl"
      >
        <header className="flex h-16 shrink-0 items-center gap-4 border-b border-border-light bg-surface-primary px-4 sm:px-5">
          <div className="flex min-w-0 shrink-0 items-center gap-3">
            <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-oe-blue text-white">
              <SlidersHorizontal size={18} aria-hidden />
            </span>
            <div className="min-w-0">
              <div id={titleId} className="truncate text-sm font-semibold text-content-primary">
                {title}
              </div>
              {subtitle && <div className="truncate text-xs text-content-tertiary">{subtitle}</div>}
            </div>
          </div>
          <div className="hidden min-w-0 flex-1 justify-center md:flex">{center}</div>
          <div className="ms-auto flex shrink-0 items-center gap-2">
            {actions}
            {onClose && (
              <button
                type="button"
                onClick={onClose}
                aria-label={t('common.close', { defaultValue: 'Close' })}
                className="flex h-8 w-8 items-center justify-center rounded-lg text-content-tertiary hover:bg-surface-secondary hover:text-content-primary"
              >
                <X size={18} aria-hidden />
              </button>
            )}
          </div>
        </header>
        <div className="flex min-h-0 flex-1 flex-col overflow-hidden px-4 py-4 sm:px-5">{children}</div>
        {footer && (
          <footer className="flex h-16 shrink-0 items-center gap-3 border-t border-border-light bg-surface-primary px-4 sm:px-5">
            {footer}
          </footer>
        )}
      </div>
    </div>,
    document.body,
  );
}

/** "STEP 2 OF 4" + heading + one line, focus lands on the heading when the step changes. */
export function StepHeading({ overline, title, lead }: { overline: string; title: string; lead?: string }) {
  return (
    <div className="mb-3 shrink-0">
      <div className="text-2xs font-semibold uppercase tracking-wide text-oe-blue">{overline}</div>
      <h2
        tabIndex={-1}
        // Focus lands here on every step for screen readers; it is not a control, so no ring.
        style={{ outline: 'none', boxShadow: 'none' }}
        className="mt-0.5 text-2xl font-semibold text-content-primary"
        data-step-heading
      >
        {title}
      </h2>
      {lead && <p className="mt-1 max-w-3xl text-sm text-content-secondary">{lead}</p>}
    </div>
  );
}
