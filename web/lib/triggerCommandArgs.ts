/** Default JSON for the trigger editor arguments box.
 *  Status commands stay {}. Display commands use the versioned Revel
 *  payload Ted can edit before save. */

const STATUS_COMMANDS = new Set([
  "revel_get_status",
  "revel_get_screenshot",
  "status",
  "screenshot",
]);

const MESSAGE_COMMANDS = new Set([
  "revel_show_message",
  "nexus_show_message",
]);

const MEDIA_COMMANDS = new Set([
  "revel_show_image",
  "nexus_show_image",
  "revel_play_video",
  "nexus_play_video",
]);

export function defaultTriggerArguments(commandName: string): Record<string, unknown> {
  const name = (commandName || "").trim();
  if (!name || STATUS_COMMANDS.has(name)) return {};
  if (MESSAGE_COMMANDS.has(name)) return { v: 1, text: "" };
  if (MEDIA_COMMANDS.has(name)) return { v: 1, mediaId: "" };
  return { v: 1 };
}

export function formatTriggerArguments(commandName: string): string {
  return JSON.stringify(defaultTriggerArguments(commandName), null, 2);
}
