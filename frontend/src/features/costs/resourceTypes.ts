// Resource type of a cost item (labour / material / equipment / subcontractor / other).
// Stored by the backend in `classification.resource_type`, the same vocabulary the
// bill of quantities and cost control use for a resource's `type`.

export const RESOURCE_TYPES = ['labor', 'material', 'equipment', 'subcontractor', 'other'] as const;
export type ResourceType = (typeof RESOURCE_TYPES)[number];

const DEFAULT_LABELS: Record<ResourceType, string> = {
  labor: 'Labor',
  material: 'Material',
  equipment: 'Equipment',
  subcontractor: 'Subcontractor',
  other: 'Other',
};

/** The item's resource type, or '' when it has none or an unknown one. */
export function resourceTypeOf(item: {
  resource_type?: string | null;
  classification?: Record<string, string> | null;
}): ResourceType | '' {
  const raw = (item.resource_type || item.classification?.resource_type || '').trim().toLowerCase();
  return (RESOURCE_TYPES as readonly string[]).includes(raw) ? (raw as ResourceType) : '';
}

export function resourceTypeLabel(
  t: (key: string, opts?: Record<string, unknown>) => string,
  type: ResourceType,
): string {
  return t(`costs.resource_type_${type}`, { defaultValue: DEFAULT_LABELS[type] });
}

/** `classification` with the chosen type merged in; an empty choice removes the key. */
export function withResourceType(
  classification: Record<string, string> | null | undefined,
  type: ResourceType | '',
): Record<string, string> {
  const next = { ...(classification ?? {}) };
  if (type) next.resource_type = type;
  else delete next.resource_type;
  return next;
}
