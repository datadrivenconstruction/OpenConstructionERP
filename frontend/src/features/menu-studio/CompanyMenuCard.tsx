// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Settings > Company > Menu: the company menu at a glance and the way into Menu Studio.

import { useTranslation } from 'react-i18next';
import { SlidersHorizontal } from 'lucide-react';
import { Button, Card } from '@/shared/ui';
import { useCompanyMenu } from './menuStudioApi';
import { useMenuStudioStore } from './useMenuStudioStore';

export function CompanyMenuCard() {
  const { t } = useTranslation();
  const { data, isLoading } = useCompanyMenu();
  const openStudio = useMenuStudioStore((s) => s.openStudio);
  const rows = data?.payload?.items.length ?? 0;
  return (
    <Card className="flex items-center gap-4" data-testid="settings-company-menu">
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-oe-blue/10 text-oe-blue">
        <SlidersHorizontal size={18} aria-hidden />
      </span>
      <div className="min-w-0 flex-1">
        <h3 className="oe-card-title">{t('menu_studio.settings_title', { defaultValue: 'Company menu' })}</h3>
        <p className="text-sm text-content-secondary">
          {isLoading
            ? '\u00a0'
            : data?.version
              ? t('menu_studio.settings_live', { defaultValue: 'Version {{n}}. Rows: {{rows}}. Every other module is under More modules.', n: data.version, rows })
              : t('menu_studio.no_company_menu', { defaultValue: 'No company menu yet: everyone sees every module' })}
        </p>
      </div>
      <Button variant="secondary" onClick={() => openStudio(data?.can_publish ? 'company' : 'mine')}>
        {t('menu_studio.customize', { defaultValue: 'Customize menu' })}
      </Button>
    </Card>
  );
}
