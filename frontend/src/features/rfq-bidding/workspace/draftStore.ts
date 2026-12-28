// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Unsaved drafts live in the tab, one set per bill, so a reload or a look at
// another page does not lose the split.

import type { RequestKind } from './api';
import type { Draft } from './model';

const key = (boqId: string) => `oce.request-workspace.${boqId}`;

export function newDraft(kind: RequestKind): Draft {
  const id =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID()
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  return { id, kind, title: '', deadline: '', contactIds: [], lines: [] };
}

export function loadDrafts(boqId: string): Draft[] {
  try {
    const stored: unknown = JSON.parse(sessionStorage.getItem(key(boqId)) ?? '[]');
    return Array.isArray(stored) ? (stored as Draft[]).filter((d) => d?.id && Array.isArray(d.lines)) : [];
  } catch {
    return [];
  }
}

export function storeDrafts(boqId: string, drafts: readonly Draft[]): void {
  try {
    const kept = drafts.filter((d) => d.lines.length > 0 || d.title.trim());
    if (kept.length > 0) sessionStorage.setItem(key(boqId), JSON.stringify(kept));
    else sessionStorage.removeItem(key(boqId));
  } catch {
    // Storage is full or blocked: the drafts still live on the page.
  }
}
