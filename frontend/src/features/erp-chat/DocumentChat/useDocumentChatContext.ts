// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useMemo } from 'react';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useModuleStore } from '@/stores/useModuleStore';
import { assistantActionIds } from '@/shared/lib/actions/askAi';
import { moduleClientContext, moduleForDocumentKind, useChatPageContextStore, type PageStateValue } from '../chatPageContext';
import type { DocumentRef } from './types';
import { useDocumentChatStore, type ViewerState } from './useDocumentChatStore';

/** `client_context` of a chat request, with the open document in it. */
export interface DocumentClientContext {
  route: string;
  project_id: string | null;
  actions: string[];
  /** Module the chat is open on, e.g. `pdf_takeoff`. */
  module?: string;
  /** Live state the page reported (layers, selection, totals). */
  state?: Record<string, PageStateValue>;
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
  base: { route: string; projectId: string | null; actions: string[]; module?: string; state?: Record<string, PageStateValue> },
): DocumentClientContext {
  return {
    route: base.route,
    project_id: base.projectId,
    actions: base.actions,
    module: base.module ?? moduleForDocumentKind(doc.kind),
    ...(base.state && Object.keys(base.state).length ? { state: base.state } : {}),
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
  // A viewer next to the chat reports its page, selection and scale through the store;
  // what the host passes in `doc` wins when both are set.
  const viewer = useDocumentChatStore((s) => s.viewer);
  return useMemo(
    () => () =>
      buildDocumentClientContext({ ...viewerFields(viewer), ...definedOnly(doc), kind: doc.kind, id: doc.id }, {
        route: window.location.pathname,
        projectId: projectId ?? null,
        actions: assistantActionIds(isModuleEnabled),
        // The page registered with the global chat adds its module and live state.
        ...pageFieldsFor(doc),
      }),
    [doc, viewer, projectId, isModuleEnabled],
  );
}

function pageFieldsFor(doc: DocumentRef): { module?: string; state?: Record<string, PageStateValue> } {
  const page = useChatPageContextStore.getState().context;
  if (!page?.document || page.document.kind !== doc.kind || page.document.id !== doc.id) return {};
  return moduleClientContext(page);
}

function viewerFields(viewer: ViewerState): Partial<DocumentRef> {
  return definedOnly(viewer as Partial<DocumentRef>);
}

function definedOnly<T extends object>(obj: T): Partial<T> {
  return Object.fromEntries(
    Object.entries(obj).filter(([, v]) => v !== undefined && v !== null && !(Array.isArray(v) && v.length === 0)),
  ) as Partial<T>;
}
