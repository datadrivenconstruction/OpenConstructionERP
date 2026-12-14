// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useMemo } from 'react';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useModuleStore } from '@/stores/useModuleStore';
import { assistantActionIds } from '@/shared/lib/actions/askAi';
import type { DocumentRef } from './types';

/** `client_context` of a chat request, with the open document in it. */
export interface DocumentClientContext {
  route: string;
  project_id: string | null;
  actions: string[];
  document: {
    kind: string;
    id: string;
    version?: string;
    page?: number;
    selection: string[];
    calibration?: Record<string, string | number | boolean>;
  };
}

/** Build the context the server needs; pure, so it can be tested without React. */
export function buildDocumentClientContext(
  doc: DocumentRef,
  base: { route: string; projectId: string | null; actions: string[] },
): DocumentClientContext {
  return {
    route: base.route,
    project_id: base.projectId,
    actions: base.actions,
    document: {
      kind: doc.kind,
      id: doc.id,
      ...(doc.version ? { version: String(doc.version) } : {}),
      ...(doc.page ? { page: doc.page } : {}),
      selection: (doc.selection ?? []).slice(0, 50),
      ...(doc.calibration ? { calibration: doc.calibration } : {}),
    },
  };
}

/**
 * The context for the next message: where the person is, the open project and
 * the document with its current page, selection and calibration. Read at send
 * time, so the model sees what is on screen now, not when the panel mounted.
 */
export function useDocumentChatContext(doc: DocumentRef): () => DocumentClientContext {
  const projectId = useProjectContextStore((s) => s.activeProjectId);
  const isModuleEnabled = useModuleStore((s) => s.isModuleEnabled);
  return useMemo(
    () => () =>
      buildDocumentClientContext(doc, {
        route: window.location.pathname,
        projectId: projectId ?? null,
        actions: assistantActionIds(isModuleEnabled),
      }),
    [doc, projectId, isModuleEnabled],
  );
}
