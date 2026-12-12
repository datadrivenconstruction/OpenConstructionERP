// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The single next setup step, taken from the same six facts the dashboard's
// "Getting Started" checklist ticks. A step whose prerequisite is missing is
// skipped, so the strip never points at something the reader cannot do yet.

export interface SetupProgress {
  hasDatabase: boolean;
  hasVectors: boolean;
  aiConfigured: boolean;
  hasProjects: boolean;
  hasBoqs: boolean;
  hasQuantities: boolean;
}

export type NextStepId = 'database' | 'vectors' | 'ai' | 'project' | 'boq' | 'quantities';

export interface NextStep {
  id: NextStepId;
  titleKey: string;
  titleDefault: string;
  buttonKey: string;
  buttonDefault: string;
  to: string;
}

export interface NextStepOptions {
  /** First BOQ the quantities step opens; without one it falls back to /projects. */
  boqId?: string | null;
  /** `project`: only the BOQ steps, for a page that already sits inside a project. */
  scope?: 'workspace' | 'project';
}

const DISMISS_KEY = 'oe_next_step_dismissed';

export function nextSetupStep(
  p: SetupProgress,
  { boqId = null, scope = 'workspace' }: NextStepOptions = {},
): NextStep | null {
  const all: Array<NextStep & { done: boolean; blocked: boolean; project: boolean }> = [
    {
      id: 'database',
      titleKey: 'dashboard.step_load_db',
      titleDefault: 'Load Cost Database',
      buttonKey: 'dashboard.import_database',
      buttonDefault: 'Import Database',
      to: '/costs/import',
      done: p.hasDatabase,
      blocked: false,
      project: false,
    },
    {
      id: 'vectors',
      titleKey: 'dashboard.step_ai_search',
      titleDefault: 'Enable AI Search',
      buttonKey: 'dashboard.configure',
      buttonDefault: 'Configure',
      to: '/costs/import',
      done: p.hasVectors,
      blocked: !p.hasDatabase,
      project: false,
    },
    {
      id: 'ai',
      titleKey: 'dashboard.step_connect_ai',
      titleDefault: 'Connect AI',
      buttonKey: 'dashboard.add_api_keys',
      buttonDefault: 'Add API Keys',
      to: '/settings',
      done: p.aiConfigured,
      blocked: false,
      project: false,
    },
    {
      id: 'project',
      titleKey: 'dashboard.step_create_project',
      titleDefault: 'Create Project',
      buttonKey: 'dashboard.new_project',
      buttonDefault: 'New Project',
      to: '/projects/new',
      done: p.hasProjects,
      blocked: false,
      project: false,
    },
    {
      id: 'boq',
      titleKey: 'dashboard.step_build_boq',
      titleDefault: 'Build Your BOQ',
      buttonKey: 'dashboard.create_boq',
      buttonDefault: 'Create BOQ',
      to: '/projects',
      done: p.hasBoqs,
      blocked: !p.hasProjects,
      project: true,
    },
    {
      id: 'quantities',
      titleKey: 'dashboard.step_set_quantities',
      titleDefault: 'Set Quantities',
      buttonKey: 'dashboard.open_boq',
      buttonDefault: 'Open BOQ',
      to: boqId ? `/boq/${boqId}` : '/projects',
      done: p.hasQuantities,
      blocked: !p.hasBoqs,
      project: true,
    },
  ];
  const found = all.find((s) => !s.done && !s.blocked && (scope === 'workspace' || s.project));
  if (!found) return null;
  const { done: _d, blocked: _b, project: _p, ...step } = found;
  return step;
}

export function isNextStepDismissed(id: NextStepId): boolean {
  try {
    return localStorage.getItem(DISMISS_KEY) === id;
  } catch {
    return false;
  }
}

/** Remembers the dismissed step; the strip returns when the next step is a different one. */
export function dismissNextStep(id: NextStepId): void {
  try {
    localStorage.setItem(DISMISS_KEY, id);
  } catch {
    // Storage unavailable: the strip stays dismissed for this view only.
  }
}
