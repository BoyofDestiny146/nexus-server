import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import {
  DEVICE_CATEGORY_OPTIONS,
  companionDisplayName,
  deviceCategoryLabel,
  formatWatcherOption,
  watcherAliasPrefill,
} from "./attachWatcher.ts";
import type { DeviceRow } from "./types.ts";

const here = dirname(fileURLToPath(import.meta.url));
const devicesPage = readFileSync(join(here, "../app/devices/page.tsx"), "utf8");
const deviceRouter = readFileSync(
  join(here, "../../api/careconnect_api/routers/device.py"),
  "utf8",
);

function device(partial: Partial<DeviceRow> = {}): DeviceRow {
  return {
    id: "watcher-020000000001",
    macAddress: "02:00:00:00:00:01",
    clientDeviceId: null,
    agentId: null,
    alias: null,
    requestedName: "Betty",
    companionName: "Betty",
    deviceCategory: "thirdreality",
    deviceCategoryLabel: "Third Reality Voice Assistant",
    board: "sensecap_watcher",
    deviceType: "W1-A",
    firmwareType: "xiaozhi",
    lastConnectedAt: new Date().toISOString(),
    appVersion: "2.0.0",
    autoUpdate: 0,
    ...partial,
  };
}

test("category labels cover the commissioning set", () => {
  assert.deepEqual(
    DEVICE_CATEGORY_OPTIONS.map((opt) => opt.value),
    ["thirdreality", "m5stack", "sensecap", "other", "unknown"],
  );
  assert.equal(deviceCategoryLabel(device()), "Third Reality Voice Assistant");
  assert.equal(
    deviceCategoryLabel(device({ deviceCategory: null, deviceCategoryLabel: null })),
    "Unknown / Legacy Device",
  );
});

test("requested companion name is the attach default when alias is empty", () => {
  assert.equal(watcherAliasPrefill(device()), "Betty");
  assert.equal(companionDisplayName(device({ alias: "Front Desk" })), "Front Desk");
  assert.match(formatWatcherOption(device()), /^Betty — 02:00:00:00:00:01 — /);
});

test("Solid Agents pool shows category filter and identity fields", () => {
  assert.match(devicesPage, /aria-label="Device Category"/);
  assert.match(devicesPage, /category=/);
  assert.match(devicesPage, /companionDisplayName/);
  assert.match(devicesPage, /deviceCategoryLabel/);
  assert.match(devicesPage, /unassigned/);
  assert.match(devicesPage, /\/admin\/device\/\$\{d.id\}\/identity/);
  assert.match(devicesPage, /Keep current category/);
  assert.doesNotMatch(devicesPage, /d\.deviceCategory \|\| "unknown"/);
  assert.match(devicesPage, /d\.appVersion/);
  assert.match(devicesPage, /title="Solid Agents"/);
  assert.match(deviceRouter, /category: str \| None = Query/);
  assert.match(deviceRouter, /\/admin\/device\/\{device_id\}\/identity/);
});
