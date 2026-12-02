// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * DemoBanner — persistent warning banner shown only on the public hosted
 * demo (https://openconstructionerp.com), driven by the backend's
 * `OE_DEMO_MODE=true` env var. Tells visitors:
 *
 *   1. This is a demo. Do not upload real data or confidential documents.
 *   2. Not all modules are stable here — install locally for production work.
 *
 * Two visual layers:
 *   - A thin amber strip at the very top of every page (always visible).
 *   - A one-time modal on first page load per session, with full explanation.
 *
 * Both are hidden when the backend reports `demo_mode: false` (every fresh
 * local install). No render cost for non-demo deployments.
 */

import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, Gauge, X, Download, ExternalLink, UploadCloud } from 'lucide-react';
import { apiGet } from '@/shared/lib/api';
import { useDemoHeavy } from '@/shared/lib/demoHeavy';
import { markDemoReadOnly } from '@/stores/useDemoReadOnlyStore';
import { useDismiss } from '@/shared/hooks/useDismiss';

const SESSION_KEY = 'oe_demo_modal_dismissed';

export function DemoBanner() {
  const { t } = useTranslation();
  const [modalOpen, setModalOpen] = useState(false);

  // Reuse the shared ['system-status'] query so DashboardPage and this banner
  // share a single network call instead of firing /api/system/status twice on
  // every page render. ``staleTime: Infinity`` is fine — demo_mode is fixed
  // for the life of the deployment and the query is invalidated on logout.
  const { data } = useQuery<{ demo_mode?: boolean; demo_uploads_disabled?: boolean; demo_read_only?: boolean }>({
    queryKey: ['system-status'],
    queryFn: () => apiGet<{ demo_mode?: boolean; demo_uploads_disabled?: boolean; demo_read_only?: boolean }>('/system/status'),
    retry: false,
    staleTime: Infinity,
  });
  // Keeps the heavy-feature flag current for hover preload and background downloads.
  useDemoHeavy();
  const demoMode = data?.demo_mode === true;
  const uploadsDisabled = data?.demo_uploads_disabled === true;
  const readOnly = data?.demo_read_only === true;

  useEffect(() => {
    if (readOnly) markDemoReadOnly();
  }, [readOnly]);

  useEffect(() => {
    if (demoMode && sessionStorage.getItem(SESSION_KEY) !== '1') {
      setModalOpen(true);
    }
  }, [demoMode]);

  const closeModal = () => {
    sessionStorage.setItem(SESSION_KEY, '1');
    setModalOpen(false);
  };

  const dismiss = useDismiss({ onClose: closeModal, enabled: modalOpen });
  if (!demoMode) return null;

  return (
    <>
      {/* Persistent strip at the very top */}
      <div
        role="alert"
        className="relative z-30 flex items-center justify-center gap-x-3 gap-y-1.5 px-3 py-1.5 text-sm md:sticky md:top-0 md:z-50 md:flex-wrap md:px-4 md:py-2.5 font-medium text-amber-950 bg-gradient-to-r from-amber-300 via-amber-200 to-amber-300 border-b border-amber-500/40 shadow-sm dark:text-amber-100 dark:from-amber-900/40 dark:via-amber-800/40 dark:to-amber-900/40 dark:border-amber-500/30"
      >
        <span className="flex min-w-0 items-center gap-2">
          <AlertTriangle size={14} className="shrink-0" />
          <span className="truncate md:overflow-visible md:whitespace-normal">
            {t('demo_banner.strip_no_real_data')}
          </span>
        </span>
        {/* Performance / sample-data caveat — always visible, not just in the modal */}
        <span className="hidden items-center gap-1.5 px-2 py-0.5 rounded bg-amber-900/10 dark:bg-amber-100/10 text-xs md:flex">
          <Gauge size={12} className="shrink-0 text-semantic-warning" />
          <span className="text-semantic-warning">
            {t('demo_banner.strip_perf_caveat')}
          </span>
        </span>
        {uploadsDisabled && (
          <span className="hidden items-center gap-1.5 px-2 py-0.5 rounded bg-amber-900/10 dark:bg-amber-100/10 text-xs md:flex">
            <UploadCloud size={12} className="shrink-0 text-semantic-warning" />
            <span className="text-semantic-warning">
              {t('demo_banner.strip_uploads_off', {
                defaultValue: 'Uploads are off here: please use the demo data only',
              })}
            </span>
          </span>
        )}
        <code className="hidden md:inline px-1.5 py-0.5 rounded bg-amber-900/15 text-amber-950 font-mono text-2xs dark:bg-amber-100/10 dark:text-amber-100">
          pip install openconstructionerp
        </code>
        <span className="hidden items-center gap-2.5 md:flex">
          <span className="opacity-80">{t('demo_banner.strip_or_download')}</span>
          <a
            href="https://openconstructionerp.com/download"
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 underline underline-offset-2 hover:text-semantic-warning"
          >
            <Download size={12} className="shrink-0" />
            Windows
          </a>
          <a
            href="https://openconstructionerp.com/download"
            target="_blank"
            rel="noopener noreferrer"
            className="underline underline-offset-2 hover:text-semantic-warning"
          >
            macOS
          </a>
          <a
            href="https://openconstructionerp.com/download"
            target="_blank"
            rel="noopener noreferrer"
            className="underline underline-offset-2 hover:text-semantic-warning"
          >
            Linux
          </a>
        </span>
        <button
          type="button"
          onClick={() => setModalOpen(true)}
          className="shrink-0 underline underline-offset-2 hover:text-semantic-warning"
        >
          {t('demo_banner.strip_why')}
        </button>
      </div>

      {/* One-time modal */}
      {modalOpen && (
        <div {...dismiss}
          className="fixed inset-0 z-[200] flex items-center justify-center bg-black/70 backdrop-blur-lg p-4 animate-fade-in"
          onClick={closeModal}
        >
          <div
            className="relative w-full max-w-lg rounded-2xl bg-surface-primary border border-border-light shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Header */}
            <div className="flex items-start gap-3 px-6 pt-6 pb-3">
              <div className="shrink-0 w-11 h-11 rounded-full bg-semantic-warning-bg flex items-center justify-center">
                <AlertTriangle size={22} className="text-semantic-warning" />
              </div>
              <div className="flex-1 min-w-0">
                <h2 className="text-lg font-semibold text-content-primary leading-tight">
                  {t('demo_banner.modal_title')}
                </h2>
                <p className="text-xs text-content-tertiary mt-0.5">
                  {t('demo_banner.modal_subtitle')}
                </p>
              </div>
              <button
                type="button"
                onClick={closeModal}
                aria-label={t('common.close', { defaultValue: 'Close' })}
                className="shrink-0 p-1.5 rounded-lg text-content-tertiary hover:text-content-primary hover:bg-surface-secondary transition-colors"
              >
                <X size={18} />
              </button>
            </div>

            {/* Body */}
            <div className="px-6 pb-2 space-y-3 text-sm text-content-secondary leading-relaxed">
              {/* Sample-data callout — prominent, above the bullet list */}
              <div className="flex items-start gap-2.5 rounded-lg bg-blue-50 dark:bg-blue-950/30 border border-blue-200/60 dark:border-blue-500/20 px-3 py-2.5">
                <span className="shrink-0 mt-0.5 text-blue-600 dark:text-blue-400 font-semibold text-xs uppercase tracking-wider">
                  {t('demo_banner.modal_sample_data_label')}
                </span>
                <span className="text-xs text-blue-800 dark:text-blue-300">
                  {t('demo_banner.modal_sample_data_body')}
                </span>
              </div>

              <p>
                {t('demo_banner.modal_intro_before_vps')}{' '}
                <strong className="text-content-primary">
                  OpenConstructionERP
                </strong>
                {'. '}{t('demo_banner.modal_intro_runs_on')}{' '}
                <strong className="text-content-primary">
                  {t('demo_banner.modal_intro_vps_spec')}
                </strong>{' '}
                {t('demo_banner.modal_intro_shared')}{' '}
                <strong className="text-content-primary">
                  {t('demo_banner.modal_intro_walkthrough')}
                </strong>{' '}
                {t('demo_banner.modal_intro_nothing_more')}
              </p>
              <ul className="space-y-2 pl-1">
                <li className="flex gap-2.5">
                  <span className="shrink-0 w-1.5 h-1.5 rounded-full bg-semantic-error mt-1.5" />
                  <span>
                    <strong className="text-content-primary">
                      {t('demo_banner.modal_bullet_no_data_heading')}
                    </strong>{' '}
                    {t('demo_banner.modal_bullet_no_data_body')}
                  </span>
                </li>
                <li className="flex gap-2.5">
                  <span className="shrink-0 w-1.5 h-1.5 rounded-full bg-semantic-warning mt-1.5" />
                  <span>
                    <strong className="text-content-primary">
                      {t('demo_banner.modal_bullet_perf_heading')}
                    </strong>{' '}
                    {t('demo_banner.modal_bullet_perf_body')}
                  </span>
                </li>
                <li className="flex gap-2.5">
                  <span className="shrink-0 w-1.5 h-1.5 rounded-full bg-semantic-success mt-1.5" />
                  <span>
                    <strong className="text-content-primary">
                      {t('demo_banner.modal_bullet_install_heading')}
                    </strong>{' '}
                    {t('demo_banner.modal_bullet_install_body')}
                  </span>
                </li>
              </ul>

              <div className="mt-4 rounded-lg bg-surface-secondary border border-border-light p-3">
                <div className="text-2xs font-semibold uppercase tracking-wider text-content-quaternary mb-1.5">
                  {t('demo_banner.modal_install_box_label')}
                </div>
                <code className="block font-mono text-xs text-content-primary leading-relaxed">
                  pip install openconstructionerp
                  <br />
                  openestimate init-db
                  <br />
                  openestimate serve
                </code>
              </div>
            </div>

            {/* Footer */}
            <div className="flex items-center justify-end gap-2 px-6 py-4 border-t border-border-light">
              <a
                href="https://github.com/datadrivenconstruction/OpenConstructionERP"
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-center gap-1.5 px-3 py-2 text-xs font-medium text-content-secondary hover:text-content-primary border border-border-light rounded-lg hover:bg-surface-secondary transition-colors"
              >
                <ExternalLink size={13} />
                GitHub
              </a>
              <a
                href="https://pypi.org/project/openconstructionerp/"
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-center gap-1.5 px-3 py-2 text-xs font-medium text-content-secondary hover:text-content-primary border border-border-light rounded-lg hover:bg-surface-secondary transition-colors"
              >
                <Download size={13} />
                PyPI
              </a>
              <button
                type="button"
                onClick={closeModal}
                className="px-4 py-2 text-xs font-semibold text-white bg-oe-blue rounded-lg hover:bg-oe-blue-dark transition-colors"
              >
                {t('demo_banner.modal_cta')}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
