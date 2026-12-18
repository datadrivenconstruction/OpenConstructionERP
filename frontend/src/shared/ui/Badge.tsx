// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import clsx from 'clsx';
import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';

export type BadgeVariant = 'neutral' | 'blue' | 'purple' | 'success' | 'warning' | 'error';
type BadgeSize = 'sm' | 'md';

interface BadgeProps {
  variant?: BadgeVariant;
  size?: BadgeSize;
  dot?: boolean;
  /** 12 px icon before the text; replaces `dot`. Decorative, the text carries the meaning. */
  icon?: LucideIcon;
  children: ReactNode;
  className?: string;
}

// WCAG AA contrast fix 2026-05-27 (Task #216):
//   blue.text was `text-oe-blue` (#0071e3 on #f0f7ff → 4.35:1, fails AA).
//   Swap to `text-oe-blue-text` (#005bb5 on #f0f7ff → 8.05:1, passes AA).
//   The pill backgrounds (Apple-Blue tints) stay unchanged.
const variantStyles: Record<BadgeVariant, string> = {
  neutral: 'bg-surface-secondary text-content-secondary',
  blue: 'bg-oe-blue-subtle text-oe-blue-text',
  // Added so two states that are not the same thing stop sharing blue. See
  // index.css `--oe-purple` for the contrast measurements in both themes.
  purple: 'bg-oe-purple-subtle text-oe-purple-text',
  success: 'bg-semantic-success-bg text-semantic-success',
  warning: 'bg-semantic-warning-bg text-semantic-warning',
  error: 'bg-semantic-error-bg text-semantic-error',
};

const dotColors: Record<BadgeVariant, string> = {
  neutral: 'bg-content-tertiary',
  blue: 'bg-oe-blue',
  purple: 'bg-oe-purple',
  success: 'bg-semantic-success',
  warning: 'bg-semantic-warning',
  error: 'bg-semantic-error',
};

const sizeStyles: Record<BadgeSize, string> = {
  sm: 'h-5 px-1.5 text-2xs gap-1',
  md: 'h-6 px-2 text-xs gap-1.5',
};

export function Badge({ variant = 'neutral', size = 'md', dot, icon: Icon, children, className }: BadgeProps) {
  return (
    <span
      className={clsx(
        'inline-flex items-center rounded-full font-medium whitespace-nowrap',
        'animate-scale-in',
        'transition-colors duration-fast ease-oe',
        variantStyles[variant],
        sizeStyles[size],
        className,
      )}
    >
      {Icon && <Icon size={12} className="shrink-0" aria-hidden />}
      {!Icon && dot && <span className={clsx('h-1.5 w-1.5 rounded-full shrink-0', dotColors[variant])} />}
      {children}
    </span>
  );
}
