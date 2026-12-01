// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
/**
 * Prebuilt project dashboards (CDE health, site control, executive summary),
 * installable on the project in the address bar. Installing twice opens the
 * dashboard the first install made.
 */

import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { LayoutTemplate, Loader2 } from 'lucide-react';
import { Button, Card } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { getErrorMessage } from '@/shared/lib/api';
import { installDashboardTemplate, listDashboardTemplates, type DashboardTemplateInfo } from './api';

/** i18n keys per known template; an unknown one shows the server's English. */
const TEMPLATE_TEXT: Record<string, { name: string; description: string }> = {
  cde_health: { name: 'bi.template_cde_health', description: 'bi.template_cde_health_desc' },
  site_control: { name: 'bi.template_site_control', description: 'bi.template_site_control_desc' },
  executive_summary: {
    name: 'bi.template_executive_summary',
    description: 'bi.template_executive_summary_desc',
  },
};

export function DashboardTemplatesStrip({
  projectId,
  onOpen,
}: {
  projectId: string;
  onOpen: (dashboardId: string) => void;
}) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const templatesQ = useQuery({
    queryKey: ['bi', 'dashboard-templates'],
    queryFn: listDashboardTemplates,
    staleTime: 5 * 60_000,
  });
  const installM = useMutation({
    mutationFn: (code: string) => installDashboardTemplate(code, projectId),
    onSuccess: (dashboard) => {
      qc.invalidateQueries({ queryKey: ['bi', 'dashboards'] });
      addToast({
        type: 'success',
        title: t('bi.template_installed', { defaultValue: 'Dashboard ready' }),
      });
      onOpen(dashboard.id);
    },
    onError: (e: Error) =>
      addToast({
        type: 'error',
        title: t('bi.template_install_failed', { defaultValue: 'Could not install the dashboard' }),
        message: getErrorMessage(e),
      }),
  });

  const templates = templatesQ.data ?? [];
  if (templates.length === 0) return null;
  const text = (tpl: DashboardTemplateInfo) => {
    const keys = TEMPLATE_TEXT[tpl.code];
    return keys
      ? {
          name: t(keys.name, { defaultValue: tpl.name }),
          description: t(keys.description, { defaultValue: tpl.description }),
        }
      : { name: tpl.name, description: tpl.description };
  };

  return (
    <section className="space-y-2" aria-label={t('bi.templates', { defaultValue: 'Project dashboards' })}>
      <p className="oe-overline">{t('bi.templates', { defaultValue: 'Project dashboards' })}</p>
      <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
        {templates.map((tpl) => {
          const { name, description } = text(tpl);
          const busy = installM.isPending && installM.variables === tpl.code;
          return (
            <Card key={tpl.code} padding="md" className="flex flex-col gap-2">
              <div className="flex items-center gap-2">
                <LayoutTemplate size={16} className="text-oe-blue" />
                <p className="text-sm font-semibold text-content-primary">{name}</p>
              </div>
              <p className="flex-1 text-xs text-content-secondary">{description}</p>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => installM.mutate(tpl.code)}
                disabled={installM.isPending}
                icon={busy ? <Loader2 size={14} className="animate-spin" /> : undefined}
              >
                {t('bi.template_install', { defaultValue: 'Add to project' })}
              </Button>
            </Card>
          );
        })}
      </div>
    </section>
  );
}
