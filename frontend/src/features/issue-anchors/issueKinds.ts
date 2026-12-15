// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Display metadata for anchored issue kinds: label, short tag and colour,
 * shared by the sheet pins, the model markers and the raise-issue dialog.
 */

import type { AnchorKind, StatusBucket } from './api';

export interface KindMeta {
  kind: AnchorKind;
  labelKey: string;
  defaultLabel: string;
  /** One or two letters drawn inside a pin or marker. */
  tag: string;
  /** Categorical colour of the kind (pins of open issues). */
  color: string;
}

export const KIND_META: Record<AnchorKind, KindMeta> = {
  rfi: { kind: 'rfi', labelKey: 'issue_anchors.kind_rfi', defaultLabel: 'RFI', tag: 'R', color: '#2563eb' },
  ncr: { kind: 'ncr', labelKey: 'issue_anchors.kind_ncr', defaultLabel: 'NCR', tag: 'N', color: '#dc2626' },
  punch: { kind: 'punch', labelKey: 'issue_anchors.kind_punch', defaultLabel: 'Punch item', tag: 'P', color: '#ea580c' },
  inspection: {
    kind: 'inspection',
    labelKey: 'issue_anchors.kind_inspection',
    defaultLabel: 'Inspection',
    tag: 'I',
    color: '#0d9488',
  },
  task: { kind: 'task', labelKey: 'issue_anchors.kind_task', defaultLabel: 'Task', tag: 'T', color: '#7c3aed' },
  bcf: { kind: 'bcf', labelKey: 'issue_anchors.kind_bcf', defaultLabel: 'BCF topic', tag: 'B', color: '#0891b2' },
  interface: {
    kind: 'interface',
    labelKey: 'issue_anchors.kind_interface',
    defaultLabel: 'Interface',
    tag: 'F',
    color: '#be185d',
  },
};

/** Kinds that can be raised from a sheet point or a markup. */
export const SHEET_KINDS: AnchorKind[] = ['rfi', 'ncr', 'punch', 'inspection', 'task'];
/** Kinds that can be raised from a model selection (BCF needs a model). */
export const MODEL_KINDS: AnchorKind[] = ['rfi', 'ncr', 'punch', 'inspection', 'task', 'bcf'];

/** Colour of closed issues, whatever their kind. */
export const CLOSED_COLOR = '#9ca3af';

/** Marker colour: the kind's colour while open, neutral grey once closed. */
export function issueColor(kind: AnchorKind, bucket: StatusBucket | string | null | undefined): string {
  if (bucket === 'closed') return CLOSED_COLOR;
  return KIND_META[kind]?.color ?? '#6b7280';
}

export function isAnchorKind(value: string): value is AnchorKind {
  return value in KIND_META;
}
