/** Path of a model's viewer URL. The query string (e.g. ?highlight=) must survive the redirect. */
export function bimModelPath(basePath: string, modelId: string, search: string): string {
  const q = search && !search.startsWith('?') ? `?${search}` : search;
  return `${basePath}/${modelId}${q === '?' ? '' : q}`;
}

/** Viewer URL that opens a model with the given elements highlighted (BOQ "show in model"). */
export function bimHighlightUrl(modelId: string, elementIds: string[]): string {
  return `/bim/${encodeURIComponent(modelId)}?highlight=${encodeURIComponent(elementIds.join(','))}`;
}
