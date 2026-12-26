/** Typed zone names. Nexus puts the exact text into the display JSON. */

export function zoneFromArguments(argumentsValue: Record<string, unknown> | null | undefined): string {
  const zone = argumentsValue?.zone ?? argumentsValue?.zoneName;
  return typeof zone === "string" ? zone : "";
}

export function parseKeywords(raw: string): string[] {
  return raw
    .split(/[\n,]/)
    .map((part) => part.trim())
    .filter(Boolean);
}
