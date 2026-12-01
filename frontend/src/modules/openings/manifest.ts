// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { lazy } from 'react';
import { SquareDashed } from 'lucide-react';
import type { ModuleManifest } from '../_types';

const Page = lazy(() => import('@/features/openings/OpeningsPage'));

// The sidebar row is static in the coordination group (navCatalog), so navItems stays empty.
export const manifest: ModuleManifest = {
  id: 'openings',
  name: 'openings.title',
  description: 'openings.module_description',
  version: '0.1.0',
  icon: SquareDashed,
  category: 'tools',
  defaultEnabled: true,
  depends: [],
  routes: [
    { path: '/openings', title: 'openings.title', component: Page },
    { path: '/openings/:openingId', title: 'openings.title', component: Page },
  ],
  navItems: [],
};
