// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Document agent: typed client for /api/v1/doc-assistant/document-agent/*.
import { apiGet, apiPost } from '@/shared/lib/api';

export type SourceKind = 'document' | 'rfi';
export interface AgentSource { kind: SourceKind; id: string; title: string; category: string; revision: string | null }

export interface Citation {
  source_kind: SourceKind;
  source_id: string;
  kind: 'paragraph' | 'cell';
  page?: number;
  paragraph?: number;
  clause?: string;
  table?: number;
  row?: number;
  col?: number;
  column?: string;
  field?: string;
  label: string;
  quote: string;
}
export interface Clause { category: string; values: Record<string, unknown>; citations: Citation[]; label: string }
export interface Flag { code: string; severity: 'high' | 'medium' | 'low'; category: string; message: string; citations: Citation[] }
export interface SourceInfo { source_kind: SourceKind; source_id: string; title: string; revision: string | null; link: string }

export interface Analysis {
  source: SourceInfo;
  status: 'ok' | 'no_text';
  units: number;
  pages?: number;
  clauses: Clause[];
  flags: Flag[];
  not_found: string[];
  dropped: number;
}
export interface Answer {
  source: SourceInfo;
  question: string;
  status: 'answered' | 'refused';
  reason?: 'no_text' | 'not_in_document' | 'no_citation';
  mode: 'generated' | 'extractive' | 'none';
  confidence: number;
  claims: { text: string; citations: Citation[] }[];
  dropped: { text?: string; reason: string }[];
}

export const documentAgentApi = {
  sources: (projectId: string) => apiGet<{ items: AgentSource[] }>(`/v1/doc-assistant/document-agent/sources?project_id=${encodeURIComponent(projectId)}`),
  analyze: (body: { project_id: string; kind: SourceKind; source_id: string }) => apiPost<Analysis>(`/v1/doc-assistant/document-agent/analyze`, body),
  ask: (body: { project_id: string; kind: SourceKind; source_id: string; question: string; locale?: string }) =>
    apiPost<Answer>(`/v1/doc-assistant/document-agent/ask`, body),
};
