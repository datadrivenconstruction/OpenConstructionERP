// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useModuleStore } from '@/stores/useModuleStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { ProductSpecsSettingsCard } from './SpecExtras';

/** Shown in Market & standards only when the module is on and a project is open. */
export function ProductSpecsSettingsSlot() {
  const enabled = useModuleStore((s) => s.isModuleEnabled('oe_product_specs'));
  const projectId = useProjectContextStore((s) => s.activeProjectId) ?? '';
  if (!enabled || !projectId) return null;
  return <ProductSpecsSettingsCard projectId={projectId} />;
}
