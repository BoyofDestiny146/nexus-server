/** Static export only prerenders `/triggers/_/`. Live Caddy falls unknown
 *  paths back to `/patients/_/`, so Open cannot use `/triggers/{id}/`.
 *  The dummy trigger page is a real file, and the library id travels in
 *  the query string. Path ids still work if a later Caddy rule serves
 *  `/triggers/_/` for `/triggers/{id}/`. */

export function triggerLibraryHref(id: string | number): string {
  return `/triggers/_/?id=${encodeURIComponent(String(id))}`;
}

export function parseTriggerLibraryId(
  pathname: string,
  search: string = "",
): string | null {
  const query = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
  const fromQuery = (query.get("id") || "").trim();
  if (fromQuery && fromQuery !== "_") return fromQuery;

  const match = (pathname || "").match(/\/triggers\/([^/]+)\/?$/);
  const fromPath = (match?.[1] || "").trim();
  if (!fromPath || fromPath === "_") return null;
  return fromPath;
}
