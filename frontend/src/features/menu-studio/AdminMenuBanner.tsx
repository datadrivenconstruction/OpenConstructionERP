// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// One-time banner for admins while the company has no menu: everyone sees
// every module. Dismissed per user on this device; publishing ends it for good.

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { SlidersHorizontal, X } from 'lucide-react';
import { Button } from '@/shared/ui';
import { useAuthStore } from '@/stores/useAuthStore';
import { useCompanyMenu } from './menuStudioApi';
import { useMenuStudioStore } from './useMenuStudioStore';

const KEY = 'oe_menu_banner_dismissed';

export function AdminMenuBanner() {
  const { t } = useTranslation();
  const email = useAuthStore((s) => s.userEmail) ?? '';
  const { data } = useCompanyMenu();
  const openStudio = useMenuStudioStore((s) => s.openStudio);
  const [dismissed, setDismissed] = useState(() => {
    try {
      return localStorage.getItem(`${KEY}:${email}`) === '1';
    } catch {
      return false;
    }
  });
  if (!data?.can_publish || data.version !== null || dismissed) return null;
  const dismiss = () => {
    setDismissed(true);
    try {
      localStorage.setItem(`${KEY}:${email}`, '1');
    } catch {
      /* dismissed for this visit */
    }
  };
  return (
    <div className="mb-4 flex items-center gap-3 rounded-xl border border-oe-blue/30 bg-oe-blue/5 px-4 py-2.5" role="status">
      <SlidersHorizontal size={16} className="shrink-0 text-oe-blue" aria-hidden />
      <p className="min-w-0 flex-1 text-sm text-content-primary">
        {t('menu_studio.banner', { defaultValue: 'You are seeing every module. Make the menu fit your company.' })}
      </p>
      <Button size="sm" variant="primary" onClick={() => openStudio('company')}>
        {t('menu_studio.customize', { defaultValue: 'Customize menu' })}
      </Button>
      <button
        type="button"
        onClick={dismiss}
        aria-label={t('common.dismiss', { defaultValue: 'Dismiss' })}
        className="rounded-md p-1 text-content-tertiary hover:bg-surface-secondary hover:text-content-primary"
      >
        <X size={14} aria-hidden />
      </button>
    </div>
  );
}
