import { useTranslation } from 'react-i18next';
import { Badge } from '@/shared/ui/Badge';
import type { ModuleMaturity } from './moduleMaturity';

/**
 * Release maturity of every wizard, by the id each wizard passes to
 * <WizardMaturityBadge>. A wizard takes the label of the module that backs it
 * (`module`); scripts/module_maturity.py --check fails when the two disagree.
 * wizardMaturity.test.ts fails when a *Wizard*.tsx file has no entry here or
 * does not render the badge, so a new wizard cannot ship unlabelled.
 */
export const WIZARD_REGISTRY = {
  cdeSetup: { module: 'cde', maturity: 'stable' },
  newTransmittal: { module: 'file_transmittals', maturity: 'beta' },
  matchElements: { module: 'match_elements', maturity: 'stable' },
  moduleBuilder: { module: 'module_builder', maturity: 'beta' },
  onboarding: { module: 'onboarding', maturity: 'stable' },
  processes: { module: null, maturity: 'beta' },
  takeoffImport: { module: 'takeoff', maturity: 'stable' },
  filesExport: { module: null, maturity: 'beta' },
  filesImport: { module: null, maturity: 'beta' },
} as const satisfies Record<string, { module: string | null; maturity: ModuleMaturity }>;

export const WIZARD_MATURITY: Record<string, ModuleMaturity> = Object.fromEntries(
  Object.entries(WIZARD_REGISTRY).map(([id, w]) => [id, w.maturity]),
);

export function WizardMaturityBadge({ id }: { id: keyof typeof WIZARD_REGISTRY }) {
  const { t } = useTranslation();
  const level = WIZARD_MATURITY[id];
  if (level === 'stable') {
    return <Badge variant="success" size="sm">{t('modules.maturity.stable', { defaultValue: 'Stable' })}</Badge>;
  }
  if (level === 'beta') {
    return <Badge variant="warning" size="sm">{t('modules.maturity.beta', { defaultValue: 'Beta' })}</Badge>;
  }
  return <Badge variant="purple" size="sm">{t('modules.maturity.experimental', { defaultValue: 'Experimental' })}</Badge>;
}
