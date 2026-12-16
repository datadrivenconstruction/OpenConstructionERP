// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Guided project route: an ordered list of steps that point at existing module
 * routes. A step's "data present" state comes from the module-presence probe;
 * the human confirmation is stored in the project's own metadata
 * (`guided_route_confirmed`: step key -> ISO time), so no backend change.
 */

export interface GuidedStep {
  key: string;
  /** Existing app route this step opens. */
  to: string;
  /** Module-presence keys; any one populated means the step has data. */
  signals: readonly string[];
  /** AI/derived result a person must sign off before the step counts as done. */
  requiresConfirm: boolean;
  titleKey: string;
  title: string;
  descKey: string;
  desc: string;
}

export const GUIDED_METADATA_KEY = 'guided_route_confirmed';

export const GUIDED_STEPS: readonly GuidedStep[] = [
  {
    key: 'drawings', to: '/takeoff', signals: ['cde', 'bim', 'takeoff'], requiresConfirm: false,
    titleKey: 'guided_route.drawings.title', title: 'Upload drawings',
    descKey: 'guided_route.drawings.desc', desc: 'Add the plans or models this project is built from.',
  },
  {
    key: 'scale', to: '/takeoff', signals: [], requiresConfirm: true,
    titleKey: 'guided_route.scale.title', title: 'Verify scale',
    descKey: 'guided_route.scale.desc', desc: 'Check a known dimension on each drawing so every quantity is true to size.',
  },
  {
    key: 'takeoff', to: '/takeoff?tab=measurements', signals: ['takeoff'], requiresConfirm: true,
    titleKey: 'guided_route.takeoff.title', title: 'Review takeoff',
    descKey: 'guided_route.takeoff.desc', desc: 'Go through the measured quantities and correct what looks wrong.',
  },
  {
    key: 'boq', to: '/boq', signals: ['boq', 'bim'], requiresConfirm: true,
    titleKey: 'guided_route.boq.title', title: '3D and BOQ',
    descKey: 'guided_route.boq.desc', desc: 'Check the model and the priced bill of quantities built from it.',
  },
  {
    key: 'bid', to: '/tendering', signals: ['tendering'], requiresConfirm: true,
    titleKey: 'guided_route.bid.title', title: 'Subcontractor prices',
    descKey: 'guided_route.bid.desc', desc: 'Send the bill to subcontractors, level their prices and award each section.',
  },
  {
    key: 'proposal', to: '/boq', signals: [], requiresConfirm: true,
    titleKey: 'guided_route.proposal.title', title: 'Client proposal',
    descKey: 'guided_route.proposal.desc', desc: 'Open the bill, create the client offer, get it signed and hand the project over.',
  },
  {
    key: 'risks', to: '/risks', signals: ['risk', 'tendering'], requiresConfirm: true,
    titleKey: 'guided_route.risks.title', title: 'Risks and bids',
    descKey: 'guided_route.risks.desc', desc: 'Review the risk register and the bid packages before you commit.',
  },
  {
    key: 'field', to: '/field-reports', signals: ['field_reports', 'daily_diary'], requiresConfirm: true,
    titleKey: 'guided_route.field.title', title: 'Field approvals',
    descKey: 'guided_route.field.desc', desc: 'Approve what the site reports before it reaches the books.',
  },
];

export type GuidedStatus = 'todo' | 'review' | 'done';

export interface GuidedStepState {
  step: GuidedStep;
  hasData: boolean;
  confirmedAt: string | null;
  /** todo: nothing yet; review: waiting for a person; done: finished. */
  status: GuidedStatus;
}

export function readConfirmations(metadata: unknown): Record<string, string> {
  const raw = (metadata as Record<string, unknown> | null | undefined)?.[GUIDED_METADATA_KEY];
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {};
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(raw)) if (typeof v === 'string' && v) out[k] = v;
  return out;
}

export function deriveGuidedSteps(
  presence: Record<string, boolean> | undefined,
  confirmations: Record<string, string>,
): GuidedStepState[] {
  return GUIDED_STEPS.map((step) => {
    const hasData = step.signals.some((s) => presence?.[s] === true);
    const confirmedAt = confirmations[step.key] ?? null;
    let status: GuidedStatus = 'todo';
    if (step.requiresConfirm) {
      if (confirmedAt) status = 'done';
      else if (hasData || step.signals.length === 0) status = 'review';
    } else if (hasData || confirmedAt) {
      status = 'done';
    }
    return { step, hasData, confirmedAt, status };
  });
}

/** First step that is not done; null when the whole route is finished. */
export function currentGuidedStep(states: readonly GuidedStepState[]): GuidedStepState | null {
  return states.find((s) => s.status !== 'done') ?? null;
}

/** Metadata patch that sets (or, when `confirm` is false, clears) one confirmation. */
export function confirmationPatch(
  metadata: unknown,
  key: string,
  confirm: boolean,
  now: Date = new Date(),
): Record<string, unknown> {
  const next = { ...readConfirmations(metadata) };
  if (confirm) next[key] = now.toISOString();
  else delete next[key];
  return { [GUIDED_METADATA_KEY]: next };
}
