import { useTranslation } from 'react-i18next';
import { ExternalLink, MessagesSquare, MessageSquareWarning } from 'lucide-react';
import clsx from 'clsx';
import { communityUrl, problemReportUrl, useCommunityLinksEnabled } from '@/shared/lib/community';

/** Quiet sidebar row to the community page; `compact` is the icon-only rail variant. */
export function SidebarCommunityLink({ compact = false }: { compact?: boolean }) {
  const { t } = useTranslation();
  const enabled = useCommunityLinksEnabled();
  if (!enabled) return null;
  const label = t('community.sidebar_label', { defaultValue: 'Community · Feedback' });
  const hint = t('community.sidebar_hint', { defaultValue: 'Ask, report a problem or suggest an idea' });
  if (compact) {
    return (
      <a
        href={communityUrl()}
        target="_blank"
        rel="noopener noreferrer"
        title={`${label}: ${hint}`}
        aria-label={label}
        data-testid="sidebar-community-link"
        className="flex h-8 w-8 items-center justify-center rounded-md text-content-tertiary hover:bg-surface-secondary hover:text-content-primary transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40"
      >
        <MessagesSquare size={14} strokeWidth={1.75} aria-hidden />
      </a>
    );
  }
  return (
    <a
      href={communityUrl()}
      target="_blank"
      rel="noopener noreferrer"
      title={hint}
      data-testid="sidebar-community-link"
      className="group flex h-7 w-full items-center gap-1.5 rounded-md px-2 text-2xs font-medium text-content-tertiary hover:bg-surface-secondary hover:text-content-primary transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40"
    >
      <MessagesSquare size={13} strokeWidth={1.75} aria-hidden className="shrink-0" />
      <span className="min-w-0 flex-1 truncate">{label}</span>
      <ExternalLink
        size={11}
        strokeWidth={1.75}
        aria-hidden
        className="shrink-0 opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100"
      />
    </a>
  );
}

interface ReportProblemButtonProps {
  /** Error text; masked and truncated before it leaves the app. */
  message?: string | null;
  /** Short label of the failing area, e.g. "Import". */
  context?: string;
  className?: string;
  size?: 'sm' | 'md';
}

/**
 * "Report this problem": opens the community composer as a bug, prefilled
 * with app version, route shape and the masked error. Never submits anything.
 */
export function ReportProblemButton({ message, context, className, size = 'md' }: ReportProblemButtonProps) {
  const { t } = useTranslation();
  const enabled = useCommunityLinksEnabled();
  if (!enabled) return null;
  return (
    <ReportProblemLink
      message={message}
      context={context}
      className={className}
      size={size}
      label={t('community.report_problem', { defaultValue: 'Report this problem' })}
      hint={t('community.report_problem_hint', {
        defaultValue: 'Opens the community page with the error details filled in. You review before posting.',
      })}
    />
  );
}

/** Same link for places outside a Router (global error boundary). */
export function ReportProblemLink({
  message,
  context,
  className,
  size = 'md',
  label,
  hint,
  pathname,
}: ReportProblemButtonProps & { label: string; hint: string; pathname?: string }) {
  return (
    <a
      href={problemReportUrl({ pathname: pathname ?? window.location?.pathname, message, context })}
      target="_blank"
      rel="noopener noreferrer"
      title={hint}
      data-testid="report-problem-link"
      className={clsx(
        'inline-flex items-center justify-center gap-1.5 rounded-lg border border-border-light bg-surface-primary font-medium text-content-secondary',
        'hover:bg-surface-secondary hover:text-content-primary transition-colors',
        'focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
        size === 'sm' ? 'h-7 px-2.5 text-xs' : 'h-9 px-3.5 text-sm',
        className,
      )}
    >
      <MessageSquareWarning size={size === 'sm' ? 13 : 15} strokeWidth={1.75} aria-hidden />
      <span>{label}</span>
      <ExternalLink size={11} strokeWidth={1.75} aria-hidden className="text-content-quaternary" />
    </a>
  );
}

