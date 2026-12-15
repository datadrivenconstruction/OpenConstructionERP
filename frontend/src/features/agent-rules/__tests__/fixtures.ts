// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import type { Catalog } from '../api';

export const CATALOG: Catalog = {
  sources: [
    {
      key: 'rfis', label: 'RFIs', entity_type: 'rfi', read_permission: 'rfi.read', events: ['rfi.updated'],
      fields: [
        { key: 'rfi_number', label: 'Number', type: 'text' },
        { key: 'days_overdue', label: 'Days overdue', type: 'number' },
        { key: 'is_open', label: 'Is open', type: 'bool' },
      ],
    },
    {
      key: 'boq_lines', label: 'BOQ lines', entity_type: 'boq_position', read_permission: 'boq.read', events: [],
      fields: [{ key: 'unit_rate', label: 'Unit rate', type: 'number' }],
    },
  ],
  operators: [
    { op: 'gt', types: ['number', 'date'], needs_value: true },
    { op: 'is_true', types: ['bool'], needs_value: false },
    { op: 'contains', types: ['text'], needs_value: true },
  ],
  actions: [
    { tool: 'propose_create_task', label: 'Create a task', fields: ['title', 'description'], required: ['title'], sources: [] },
    { tool: 'propose_update_boq_position', label: 'Update the BOQ line', fields: ['position_id', 'unit_rate'], required: ['position_id'], sources: ['boq_lines'] },
  ],
  trigger_types: ['manual', 'schedule', 'event'],
  match_modes: ['all', 'any'],
  templates: [],
};
