// Server component thin wrapper. Required for `output: 'export'` because
// dynamic routes need `generateStaticParams`, which can't live in the same
// file as a "use client" client component.
//
// Same static-detail strategy as Knowledge (`/knowledge/_/`):
// Next only prerenders a dummy `id: "_"`. Live Caddy has no triggers
// rewrite, so Open uses `/triggers/_/?id={libraryId}` and the client
// reads the real id from the query string.

import TriggerLibraryClient from "./TriggerLibraryClient";

export function generateStaticParams() {
  return [{ id: "_" }];
}

export const dynamicParams = true;

export default function Page() {
  return <TriggerLibraryClient />;
}
