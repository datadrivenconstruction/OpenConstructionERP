/** Path of a model's viewer URL. The query string (e.g. ?highlight=) must survive the redirect. */
export function bimModelPath(basePath: string, modelId: string, search: string): string {
  const q = search && !search.startsWith('?') ? `?${search}` : search;
  return `${basePath}/${modelId}${q === '?' ? '' : q}`;
}
