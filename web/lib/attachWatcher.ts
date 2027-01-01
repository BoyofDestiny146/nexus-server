import type { DeviceRow } from "./types";

/** Server-filtered list of Watchers with agent_id NULL. */
export const UNBOUND_WATCHERS_PATH = "/device/unbound";

/** Existing bind endpoint — same binding record as MAC-entry attach. */
export const ATTACH_DEVICE_PATH = "/device/attach";

export const EMPTY_UNBOUND_WATCHERS =
  "No unbound Watchers are available. Add or unbind a Watcher from Solid Agents first.";

export const WATCHER_ALREADY_BOUND = "watcher_already_bound";

export const WATCHER_ALREADY_BOUND_MESSAGE =
  "This Watcher is already bound to another client. Refresh and pick a different Watcher.";

export const WATCHER_ONLINE_MS = 5 * 60_000;

/** Parse a device last-connected stamp.

 *  API values are UTC. A missing zone means naive UTC from MariaDB, not local
 *  Chicago time. Chat timestamps stay on the existing local-naive path.
 */
export function parseLastConnectedAt(
  lastConnectedAt: string | null | undefined,
): number | null {
  if (!lastConnectedAt) return null;
  const raw = lastConnectedAt.trim();
  if (!raw) return null;
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw);
  const normalized = hasZone ? raw : `${raw.replace(" ", "T")}Z`;
  const t = new Date(normalized).getTime();
  return Number.isNaN(t) ? null : t;
}

export function isAttachWatcherOnline(
  lastConnectedAt: string | null | undefined,
  now = Date.now(),
): boolean {
  const t = parseLastConnectedAt(lastConnectedAt);
  if (t == null) return false;
  const age = now - t;
  return age >= 0 && age < WATCHER_ONLINE_MS;
}

/** ISO instant for relativeTime/format helpers after UTC normalization. */
export function lastConnectedAtIso(
  lastConnectedAt: string | null | undefined,
): string | null {
  const t = parseLastConnectedAt(lastConnectedAt);
  return t == null ? null : new Date(t).toISOString();
}

export const DEVICE_CATEGORY_OPTIONS: { value: string; label: string }[] = [
  { value: "thirdreality", label: "Third Reality Voice Assistant" },
  { value: "m5stack", label: "M5Stack CoreS3" },
  { value: "sensecap", label: "SenseCAP Watcher" },
  { value: "other", label: "Other" },
  { value: "unknown", label: "Unknown / Legacy Device" },
];

export function deviceCategoryLabel(
  device: Pick<DeviceRow, "deviceCategory" | "deviceCategoryLabel"> | null | undefined,
): string {
  const labeled = (device?.deviceCategoryLabel || "").trim();
  if (labeled) return labeled;
  const key = (device?.deviceCategory || "").trim().toLowerCase();
  const match = DEVICE_CATEGORY_OPTIONS.find((opt) => opt.value === key);
  return match ? match.label : "Unknown / Legacy Device";
}

export function companionDisplayName(
  device: Pick<DeviceRow, "alias" | "requestedName" | "companionName"> | null | undefined,
): string {
  const assigned = (device?.alias || "").trim();
  if (assigned) return assigned;
  const companion = (device?.companionName || "").trim();
  if (companion) return companion;
  return (device?.requestedName || "").trim();
}

/** Dropdown label: alias — MAC — Online, omitting alias when missing. */
export function formatWatcherOption(
  device: Pick<DeviceRow, "alias" | "requestedName" | "companionName" | "macAddress" | "lastConnectedAt">,
  now = Date.now(),
): string {
  const mac = (device.macAddress || "").trim() || "unknown";
  const state = isAttachWatcherOnline(device.lastConnectedAt, now) ? "Online" : "Offline";
  const name = companionDisplayName(device);
  return name ? `${name} — ${mac} — ${state}` : `${mac} — ${state}`;
}

export function watcherAliasPrefill(
  device: Pick<DeviceRow, "alias" | "requestedName" | "companionName"> | null | undefined,
): string {
  return companionDisplayName(device);
}

export function canAttachWatcher(opts: {
  selectedId: string;
  unboundCount: number;
  busy?: boolean;
  loading?: boolean;
}): boolean {
  if (opts.loading || opts.busy) return false;
  if (opts.unboundCount <= 0) return false;
  return Boolean(opts.selectedId);
}

/** POST /device/attach body. Never includes force — the server rejects already-bound Watchers. */
export function attachWatcherPayload(
  agentId: string,
  device: Pick<DeviceRow, "macAddress" | "deviceType" | "firmwareType">,
  alias: string,
): {
  agentId: string;
  eui: string;
  alias?: string;
  deviceType: NonNullable<DeviceRow["deviceType"]>;
  firmwareType: NonNullable<DeviceRow["firmwareType"]>;
} {
  const trimmed = alias.trim();
  return {
    agentId,
    eui: device.macAddress,
    ...(trimmed ? { alias: trimmed } : {}),
    deviceType: device.deviceType || "W1-A",
    firmwareType: device.firmwareType || "xiaozhi",
  };
}

export function attachWatcherErrorMessage(err: unknown): string {
  if (err && typeof err === "object") {
    const code = "code" in err ? Number((err as { code?: number }).code) : 0;
    const message = "message" in err ? String((err as { message?: string }).message || "") : "";
    if (code === 409 || message.includes(WATCHER_ALREADY_BOUND)) {
      return WATCHER_ALREADY_BOUND_MESSAGE;
    }
    if (message) return message;
  }
  return "Could not attach device.";
}
