// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Unlink a bill line from all its BIM elements (issue #602).
 *
 * Removes the line's element links, any ids kept only on `cad_element_ids`,
 * and the line's own model quantity links. Links that take the quantity from
 * the section above ('inherit') stay, and the quantity itself is untouched.
 * If the server refuses the link deletion (no `bim.delete`), nothing else is
 * touched.
 */
import type { QuantityLink } from '../api';

export interface UnlinkDeps {
  listLinks: (positionId: string) => Promise<{ items: { id: string }[] }>;
  deleteLink: (linkId: string) => Promise<void>;
  getQuantityLinks: (positionId: string) => Promise<QuantityLink[]>;
  deleteQuantityLink: (positionId: string, linkId: string) => Promise<unknown>;
  /** The ids still mirrored on the line itself, read after its links are gone. */
  getCadElementIds: (positionId: string) => Promise<string[]>;
  clearCadElementIds: (positionId: string) => Promise<unknown>;
}

export type UnlinkResult =
  | { status: 'ok'; removedLinks: number; removedQuantityLinks: number; keptInherited: number }
  | { status: 'forbidden' };

function isForbidden(err: unknown): boolean {
  return (
    typeof err === 'object' &&
    err !== null &&
    (err as { status?: unknown }).status === 403
  );
}

/** Own quantity links are removed; 'inherit' ones (elements of the section above) stay. */
export function splitQuantityLinks(links: QuantityLink[]): { own: QuantityLink[]; inherited: QuantityLink[] } {
  const own: QuantityLink[] = [];
  const inherited: QuantityLink[] = [];
  for (const l of links) (l.element_source === 'inherit' ? inherited : own).push(l);
  return { own, inherited };
}

export async function unlinkPositionFromModel(positionId: string, deps: UnlinkDeps): Promise<UnlinkResult> {
  const { items } = await deps.listLinks(positionId);
  let removedLinks = 0;
  for (const link of items) {
    try {
      await deps.deleteLink(link.id);
      removedLinks += 1;
    } catch (err) {
      if (isForbidden(err)) return { status: 'forbidden' };
      throw err;
    }
  }
  // Deleting a link drops its own id from the line; whatever is left has no
  // link row behind it. Only then write, since a line edit also reaches the
  // occurrences linked to it.
  if ((await deps.getCadElementIds(positionId)).length > 0) await deps.clearCadElementIds(positionId);
  const { own, inherited } = splitQuantityLinks(await deps.getQuantityLinks(positionId));
  for (const l of own) await deps.deleteQuantityLink(positionId, l.id);
  return { status: 'ok', removedLinks, removedQuantityLinks: own.length, keptInherited: inherited.length };
}
