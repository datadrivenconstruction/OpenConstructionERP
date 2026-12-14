// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// /onboarding: Quick setup by default, the Advanced wizard on request. The
// choice is remembered; each mode offers the switch to the other and both keep
// their answers.

import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Zap } from 'lucide-react';
import { apiGet } from '@/shared/lib/api';
import { useMeOnboardingQueryKey } from '@/app/layout/meOnboardingQuery';
import { OnboardingWizard, resolveCompletedGate } from '@/features/onboarding/OnboardingWizard';
import { ONBOARDING_MODE_KEY, QuickOnboarding } from './QuickOnboarding';

function readMode(): 'quick' | 'advanced' {
  try {
    return localStorage.getItem(ONBOARDING_MODE_KEY) === 'advanced' ? 'advanced' : 'quick';
  } catch {
    return 'quick';
  }
}

export function OnboardingEntry() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [mode, setMode] = useState(readMode);
  // Same gate as the wizard: a finished company goes to the app; decided once,
  // on a fresh server answer, so finishing Quick setup is not yanked mid-toast.
  const gateKey = useMeOnboardingQueryKey();
  const { data, isFetchedAfterMount } = useQuery({
    queryKey: gateKey,
    queryFn: () => apiGet<{ completed: boolean }>('/v1/users/me/onboarding/').catch(() => null),
    retry: false,
    staleTime: 0,
  });
  const [done, setDone] = useState<boolean | null>(null);
  useEffect(() => {
    if (done !== null || !isFetchedAfterMount || data === undefined) return;
    setDone(resolveCompletedGate(data));
  }, [done, isFetchedAfterMount, data]);
  useEffect(() => {
    if (done && mode === 'quick') navigate('/', { replace: true });
  }, [done, mode, navigate]);
  const toQuick = () => {
    try {
      localStorage.setItem(ONBOARDING_MODE_KEY, 'quick');
    } catch {
      /* ignore */
    }
    setMode('quick');
  };
  if (mode === 'quick') {
    // The wizard keeps its own gate; Quick waits for the answer so a finished company never sees it flash.
    if (done !== false) return null;
    return <QuickOnboarding onAdvanced={() => setMode('advanced')} />;
  }
  return (
    <>
      <OnboardingWizard />
      <button
        type="button"
        onClick={toQuick}
        data-testid="onboarding-switch-quick"
        className="fixed bottom-4 end-4 z-sticky flex h-8 items-center gap-1.5 rounded-lg border border-border-light bg-surface-primary px-3 text-xs font-medium text-content-primary shadow-md hover:bg-surface-secondary"
      >
        <Zap size={13} className="text-oe-blue" aria-hidden />
        {t('onboarding.switch_quick', { defaultValue: 'Switch to Quick setup' })}
      </button>
    </>
  );
}
