/** Release maturity a module manifest declares. */
export type ModuleMaturity = 'stable' | 'beta' | 'experimental';
export type MaturityFilter = 'all' | ModuleMaturity;

export const MATURITY_FILTERS: readonly MaturityFilter[] = ['all', 'stable', 'beta', 'experimental'];

/** The declared maturity, or null when the server did not send a known one (an older server). */
export function declaredMaturity(mod: { maturity?: string | null }): ModuleMaturity | null {
  const m = mod.maturity;
  return m === 'stable' || m === 'beta' || m === 'experimental' ? m : null;
}

/** Nothing is hidden by default: 'all' keeps every module, a level keeps only that level. */
export function filterByMaturity<T extends { maturity?: string | null }>(
  modules: readonly T[],
  level: MaturityFilter,
): T[] {
  return level === 'all' ? [...modules] : modules.filter((m) => declaredMaturity(m) === level);
}

export function tallyMaturity(
  modules: readonly { maturity?: string | null }[],
): Record<MaturityFilter, number> {
  const out: Record<MaturityFilter, number> = { all: modules.length, stable: 0, beta: 0, experimental: 0 };
  for (const m of modules) {
    const d = declaredMaturity(m);
    if (d) out[d] += 1;
  }
  return out;
}
