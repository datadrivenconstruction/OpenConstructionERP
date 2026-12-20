// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import clsx from 'clsx';
import type { HTMLAttributes, KeyboardEvent, ReactNode } from 'react';

interface CardProps extends HTMLAttributes<HTMLDivElement> {
  padding?: 'none' | 'sm' | 'md' | 'lg';
  hoverable?: boolean;
  /**
   * Makes the whole card one control: a button role, a Tab stop, and Enter or
   * Space to activate. Use instead of onClick when the card holds no other controls.
   */
  onActivate?: () => void;
}

const paddingStyles = {
  none: '',
  sm: 'p-3',
  md: 'p-4',
  lg: 'p-5',
};

export function Card({
  padding = 'md',
  hoverable = false,
  className,
  children,
  onActivate,
  ...props
}: CardProps) {
  const activation = onActivate
    ? {
        role: 'button',
        tabIndex: 0,
        onClick: onActivate,
        onKeyDown: (e: KeyboardEvent<HTMLDivElement>) => {
          if (e.target !== e.currentTarget) return;
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            onActivate();
          }
        },
      }
    : null;
  return (
    <div
      className={clsx(
        'oe-card rounded-xl border border-border-light bg-surface-elevated',
        // transform-gpu makes every card its own stacking context, so a dropdown
        // opened inside it would paint under the next card. Lift the card that holds
        // focus or an open popup above its siblings (below the sticky header, z-30).
        'relative focus-within:z-20 has-[[aria-expanded=true]]:z-20',
        'transition-all duration-normal ease-oe transform-gpu',
        hoverable && [
          'hover:shadow-sm hover:border-border',
          'focus-within:ring-2 focus-within:ring-oe-blue/20 focus-within:border-oe-blue/40',
        ],
        paddingStyles[padding],
        activation && 'cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
        className,
      )}
      {...props}
      {...activation}
    >
      {children}
    </div>
  );
}

/* ── Card subcomponents for structured content ────────────────────────── */

interface CardHeaderProps {
  title: ReactNode;
  subtitle?: string;
  action?: ReactNode;
  className?: string;
}

export function CardHeader({ title, subtitle, action, className }: CardHeaderProps) {
  return (
    <div className={clsx('flex items-start justify-between gap-4', className)}>
      <div className="min-w-0">
        <h3 className="oe-card-title truncate">{title}</h3>
        {subtitle && (
          <p className="oe-subtitle mt-0.5">{subtitle}</p>
        )}
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}

export function CardContent({ className, children }: { className?: string; children: ReactNode }) {
  return <div className={clsx('mt-4', className)}>{children}</div>;
}

export function CardFooter({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <div
      className={clsx(
        'mt-4 flex items-center justify-end gap-3 border-t border-border-light pt-4',
        className,
      )}
    >
      {children}
    </div>
  );
}
