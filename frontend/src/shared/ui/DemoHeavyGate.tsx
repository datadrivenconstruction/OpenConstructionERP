// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Keeps a heavy feature (3D, design editor, point cloud, CAD) from mounting on
 * the hosted demo. Children render only once the server said heavy features
 * may run, so a lazy child's chunk is never fetched there.
 */

import { forwardRef, lazy, type ComponentType, type ReactNode } from 'react';
import { Loader2 } from 'lucide-react';
import { useDemoHeavy } from '@/shared/lib/demoHeavy';
import { DemoHeavyNotice } from './DemoScopeNotice';

export function HeavyGate({ children, compact = false }: { children: ReactNode; compact?: boolean }) {
  const { pending, disabled } = useDemoHeavy();
  if (pending) {
    return (
      <div className="flex h-32 items-center justify-center" data-testid="demo-heavy-pending">
        <Loader2 className="h-5 w-5 animate-spin text-oe-blue" />
      </div>
    );
  }
  if (disabled) return <DemoHeavyNotice compact={compact} />;
  return <>{children}</>;
}

/** `React.lazy` behind a `HeavyGate`: the import runs only where heavy features are on. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function heavyLazy<T extends ComponentType<any>>(
  factory: () => Promise<{ default: T }>,
  opts: { compact?: boolean } = {},
): T {
  const Lazy = lazy(factory);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const Gated = forwardRef<unknown, any>((props, ref) => (
    <HeavyGate compact={opts.compact}>
      {/* eslint-disable-next-line @typescript-eslint/no-explicit-any */}
      <Lazy {...(props as any)} ref={ref} />
    </HeavyGate>
  ));
  Gated.displayName = 'HeavyLazy';
  return Gated as unknown as T;
}
