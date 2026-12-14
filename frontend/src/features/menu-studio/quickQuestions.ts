// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The yes/no questions of Quick setup. Each names company presets, never its
// own module list, so the answer stays in step with `onboarding_presets.py`.
// "Yes" adds the modules those presets enable; "No" leaves out the modules only
// those presets bring, never a core module and never one another chosen
// company type needs.

export interface QuickQuestion {
  id: 'bim' | 'procurement' | 'site' | 'ai' | 'carbon' | 'units';
  /** Preset keys whose modules a "yes" adds. */
  presets: readonly string[];
  /** Lucide icon name, resolved by the component. */
  icon: string;
  /** Shown only when one of these company types is chosen; empty = always. */
  onlyFor?: readonly string[];
}

export const QUICK_QUESTIONS: readonly QuickQuestion[] = [
  { id: 'bim', presets: ['bim_vdc'], icon: 'Box' },
  { id: 'procurement', presets: ['procurement_manager'], icon: 'Truck' },
  { id: 'site', presets: ['site_supervisor', 'hse_manager', 'quality_manager'], icon: 'HardHat' },
  { id: 'ai', presets: [], icon: 'Sparkles' },
  { id: 'carbon', presets: ['sustainability_esg'], icon: 'Leaf' },
  {
    id: 'units',
    presets: ['real_estate_developer'],
    icon: 'Home',
    onlyFor: ['real_estate_developer', 'homebuilder', 'owner_client'],
  },
];

/** Modules the AI question adds; there is no AI preset to borrow them from. */
export const AI_MODULES: readonly string[] = ['ai', 'erp_chat'];

export type Answer = 'yes' | 'no';

interface PresetLike {
  key: string;
  enabled_modules: readonly string[];
}

/** The modules a question's "yes" brings. */
export function questionModules(q: QuickQuestion, presets: readonly PresetLike[]): Set<string> {
  if (q.id === 'ai') return new Set(AI_MODULES);
  const out = new Set<string>();
  for (const key of q.presets) for (const m of presets.find((p) => p.key === key)?.enabled_modules ?? []) out.add(m);
  return out;
}

/** The answer a company type implies before anyone touches it: "yes" when the
 *  chosen types already bring most of the question's modules, else unanswered. */
export function defaultAnswer(
  q: QuickQuestion,
  chosen: ReadonlySet<string>,
  presets: readonly PresetLike[],
): Answer | undefined {
  const base = new Set<string>();
  for (const key of chosen) for (const m of presets.find((p) => p.key === key)?.enabled_modules ?? []) base.add(m);
  const brings = [...questionModules(q, presets)];
  if (brings.length === 0) return undefined;
  const covered = brings.filter((m) => base.has(m)).length;
  return covered / brings.length >= 0.5 ? 'yes' : undefined;
}

/** Questions to show for the chosen company types. */
export function visibleQuestions(chosen: ReadonlySet<string>): QuickQuestion[] {
  return QUICK_QUESTIONS.filter((q) => !q.onlyFor || q.onlyFor.some((k) => chosen.has(k)));
}

/**
 * The module set after the answers.
 *
 * `base` is the union of the chosen company types. A "yes" adds the question's
 * modules. A "no" removes them, except core modules, modules a chosen company
 * type lists itself, and modules in `keep` (pack recommendations, which are
 * never dropped silently).
 */
export function applyAnswers(
  base: ReadonlySet<string>,
  answers: Readonly<Record<string, Answer>>,
  presets: readonly PresetLike[],
  chosen: ReadonlySet<string>,
  core: ReadonlySet<string>,
  keep: ReadonlySet<string> = new Set(),
): Set<string> {
  const out = new Set(base);
  const chosenOwn = new Set<string>();
  for (const key of chosen) for (const m of presets.find((p) => p.key === key)?.enabled_modules ?? []) chosenOwn.add(m);
  for (const q of visibleQuestions(chosen)) {
    const answer = answers[q.id];
    if (!answer) continue;
    const mods = questionModules(q, presets);
    if (answer === 'yes') mods.forEach((m) => out.add(m));
    else mods.forEach((m) => {
      if (!core.has(m) && !chosenOwn.has(m) && !keep.has(m)) out.delete(m);
    });
  }
  return out;
}
