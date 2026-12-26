/** Live W-13 zone names. Nexus builds the command and JSON from the zone. */

export const ZONE_NAMES = ["Ashely_Video", "Ashely_Images", "Default_Content"] as const;

export type ZoneName = (typeof ZONE_NAMES)[number];

const COMMAND_ZONES: Record<string, ZoneName> = {
  nexus_show_ashely_video: "Ashely_Video",
  revel_show_ashely_video: "Ashely_Video",
  nexus_show_ashely_images: "Ashely_Images",
  revel_show_ashely_images: "Ashely_Images",
  nexus_show_default_content: "Default_Content",
  revel_show_default_content: "Default_Content",
};

const ZONE_COMMANDS: Record<ZoneName, string> = {
  Ashely_Video: "nexus_show_ashely_video",
  Ashely_Images: "nexus_show_ashely_images",
  Default_Content: "nexus_show_default_content",
};

export function zoneForCommand(commandName: string | null | undefined): ZoneName | "" {
  return COMMAND_ZONES[(commandName || "").trim()] || "";
}

export function commandForZone(zoneName: string): string {
  return ZONE_COMMANDS[zoneName as ZoneName] || "";
}

export function parseKeywords(raw: string): string[] {
  return raw
    .split(/[\n,]/)
    .map((part) => part.trim())
    .filter(Boolean);
}
