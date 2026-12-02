// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The line above a list on the hosted demo that says whose data it shows: the
 * open demo's project, or every demo project. One button switches between the
 * two, so the narrowed list is never a silent filter. `DemoHeavyNotice` stands
 * in for a 3D or CAD feature the demo switches off.
 */

import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { Download, Filter } from 'lucide-react';
import type { DemoScope } from '@/shared/lib/useDemoScope';

export function DemoScopeNotice({ scope, className }: { scope: DemoScope; className?: string }) {
  const { t } = useTranslation();
  if (!scope.demoMode || !scope.project) return null;
  const name = scope.project.name;
  const narrowed = scope.projectId !== null;
  return (
    <div
      data-testid="demo-scope-notice"
      data-scope={narrowed ? 'demo' : 'all'}
      className={clsx(
        'flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-oe-blue/30 bg-oe-blue/5 px-3 py-2 text-sm text-content-secondary',
        className,
      )}
    >
      <Filter size={14} className="shrink-0 text-oe-blue" aria-hidden="true" />
      <span className="min-w-0 flex-1">
        {narrowed
          ? t('demo_scope.only_project', { defaultValue: 'Showing the {{name}} demo only.', name })
          : t('demo_scope.all_projects', { defaultValue: 'Showing every demo project.' })}
      </span>
      <button
        type="button"
        data-testid="demo-scope-toggle"
        onClick={() => scope.setShowAll(narrowed)}
        className="rounded-md px-2 py-1 font-semibold text-oe-blue hover:bg-oe-blue/10"
      >
        {narrowed
          ? t('demo_scope.show_all', { defaultValue: 'Show all demo projects' })
          : t('demo_scope.only_this', { defaultValue: 'Back to {{name}}', name })}
      </button>
    </div>
  );
}

export const DOWNLOAD_URL = 'https://openconstructionerp.com/download';

/** Shown instead of a 3D/CAD feature on the hosted demo: install locally to use it. */
export function DemoHeavyNotice({ compact = false, className }: { compact?: boolean; className?: string }) {
  const { t } = useTranslation();
  return (
    <div
      role="note"
      data-testid="demo-heavy-notice"
      className={clsx(
        'flex flex-col items-start gap-2 rounded-lg border border-oe-blue/30 bg-oe-blue/5 text-sm text-content-secondary',
        compact ? 'p-3' : 'mx-auto my-8 max-w-xl p-5',
        className,
      )}
    >
      <p className="font-semibold text-content-primary">
        {t('demo_heavy.title', { defaultValue: '3D and CAD features are off on the online demo' })}
      </p>
      {!compact && (
        <p>
          {t('demo_heavy.body', {
            defaultValue:
              'The public demo runs on a small shared server, so 3D models, the design editor, point clouds and CAD conversion are switched off here. Install OpenConstructionERP on your own computer (pip, Docker or the desktop installer) and everything, including 3D, works.',
          })}
        </p>
      )}
      <a
        href={DOWNLOAD_URL}
        target="_blank"
        rel="noopener noreferrer"
        data-testid="demo-heavy-download"
        className="inline-flex items-center gap-1.5 rounded-md bg-oe-blue px-3 py-1.5 font-semibold text-white hover:bg-oe-blue/90"
      >
        <Download size={14} aria-hidden="true" />
        {t('demo_heavy.cta', { defaultValue: 'Install locally' })}
      </a>
    </div>
  );
}
