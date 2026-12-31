import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { parseTriggerLibraryId, triggerLibraryHref } from "./triggerLibraryPath.ts";
import { defaultTriggerArguments, formatTriggerArguments } from "./triggerCommandArgs.ts";
import { parseKeywords, zoneFromArguments } from "./triggerZones.ts";

const here = dirname(fileURLToPath(import.meta.url));

test("Triggers is a primary nav item below Knowledge and above System Status", () => {
  const shell = readFileSync(join(here, "../components/AppShell.tsx"), "utf8");
  const knowledge = shell.indexOf('href: "/knowledge", label: "Knowledge"');
  const triggers = shell.indexOf('href: "/triggers", label: "Triggers"');
  const health = shell.indexOf('href: "/health", label: "System Status"');
  assert.ok(knowledge >= 0 && triggers > knowledge && health > triggers);
  assert.doesNotMatch(shell, /label="Command Triggers"/);
});

test("Triggers library page supports create, search, duplicate, and assigned agents", () => {
  const page = readFileSync(join(here, "../app/triggers/page.tsx"), "utf8");
  assert.match(page, /title="Triggers"/);
  assert.match(page, /\/trigger-libraries/);
  assert.match(page, /Duplicate/);
  assert.match(page, /assigned/);
  assert.match(page, /Library type/);
  assert.match(page, /Device Interaction/);
  assert.match(page, /Care & Wellness/);
});

test("Care and Wellness editor uses structured fields instead of required JSON", () => {
  const client = readFileSync(join(here, "../app/triggers/[id]/TriggerLibraryClient.tsx"), "utf8");
  assert.match(client, /Run Care & Wellness assessment/);
  assert.match(client, /Configure caregiver notification/);
  assert.match(client, /Look up portal information/);
  assert.match(client, /Request Portal information/);
  assert.match(client, /Portal request mode/);
  assert.match(client, /Conversational/);
  assert.match(client, /portalRequest \? \(portalRequest\.metric \|\| ""\) : "heartRate"/);
  assert.match(client, /Not configured/);
  assert.match(client, /portal_information_request/);
  assert.match(client, /latest_sensor_measurement/);
  assert.match(client, /heartRate/);
  assert.match(client, /j_style/);
  assert.match(client, /skinTemperatureC/);
  assert.match(client, /registeredDeviceId/);
  assert.match(client, /caregiver_assignment/);
  assert.doesNotMatch(client, /next_appointment/);
  assert.doesNotMatch(client, /value="jstyle"/);
  assert.match(client, /Notification message/);
  assert.match(client, /careActions/);
});

test("Open uses the dummy trigger page so Caddy does not serve Client detail", () => {
  const page = readFileSync(join(here, "../app/triggers/page.tsx"), "utf8");
  const client = readFileSync(join(here, "../app/triggers/[id]/TriggerLibraryClient.tsx"), "utf8");
  assert.match(page, /triggerLibraryHref\(row\.id\)/);
  assert.doesNotMatch(page, /href=\{`\/triggers\/\$\{row\.id\}`\}/);
  assert.match(client, /parseTriggerLibraryId/);
  assert.equal(triggerLibraryHref(1), "/triggers/_/?id=1");
  assert.equal(parseTriggerLibraryId("/careconnect/triggers/_/", "?id=1"), "1");
  assert.equal(parseTriggerLibraryId("/careconnect/triggers/1/", ""), "1");
  assert.equal(parseTriggerLibraryId("/careconnect/triggers/_/", ""), null);
});

test("Device Interaction form asks for keywords, description, and zone name", () => {
  const client = readFileSync(join(here, "../app/triggers/[id]/TriggerLibraryClient.tsx"), "utf8");
  assert.match(client, /aria-label=\{careLibrary \? "Phrases" : "Keywords"\}/);
  assert.match(client, /aria-label="Description"/);
  assert.match(client, /aria-label="Zone name"/);
  assert.match(client, /placeholder="Zone name"/);
  assert.match(client, />Zone name</);
  assert.doesNotMatch(client, /Ashely_Video|Ashely_Images|Default_Content|ZONE_NAMES/);
  assert.doesNotMatch(client, /<select[^>]*aria-label="Zone name"/);
  assert.match(client, /Advanced JSON/);
  assert.match(client, /aria-label="Arguments JSON"/);
  assert.match(client, /aria-label="Spoken response"/);
  assert.match(client, /friendly display reply/);
  assert.match(client, /zoneName: form.showAdvanced \? undefined : form.zoneName.trim\(\)/);
  assert.doesNotMatch(client, /placeholder="One phrase per line" value=\{form.phrases\}/);
  assert.equal(zoneFromArguments({ v: 1, zone: "Weather Board" }), "Weather Board");
  assert.deepEqual(parseKeywords("video\nshow video, display video"), ["video", "show video", "display video"]);
  assert.deepEqual(defaultTriggerArguments("nexus_show_zone"), { v: 1 });
  assert.equal(formatTriggerArguments("nexus_show_zone"), '{\n  "v": 1\n}');
});

test("Trigger library page does not show the simulated speech test", () => {
  const client = readFileSync(join(here, "../app/triggers/[id]/TriggerLibraryClient.tsx"), "utf8");
  assert.doesNotMatch(client, /Simulated speech test/);
  assert.doesNotMatch(client, /Agent id to test/);
  assert.doesNotMatch(client, /Dry-run test/);
  assert.match(client, /Add trigger/);
  assert.match(client, /aria-label="Zone name"/);
});

test("Virtual and solid agent pages include a Triggers section", () => {
  const patient = readFileSync(join(here, "../app/patients/[id]/PatientDetailClient.tsx"), "utf8");
  const virtual = readFileSync(join(here, "../app/virtual-agents/control/page.tsx"), "utf8");
  const panel = readFileSync(join(here, "../components/AgentTriggersPanel.tsx"), "utf8");
  const clientList = readFileSync(join(here, "../components/ClientTriggersList.tsx"), "utf8");
  assert.match(patient, /ClientTriggersList/);
  assert.doesNotMatch(patient, /AgentTriggersPanel/);
  assert.match(virtual, /AgentTriggersPanel/);
  assert.match(panel, /Assign/);
  assert.match(panel, /Copy/);
  assert.match(panel, /Assigned/);
  assert.match(panel, /Copied/);
  assert.match(panel, /Agent-specific/);
  assert.match(clientList, /\/agent\/\$\{agentId\}\/triggers/);
  assert.doesNotMatch(clientList, /Bind|Unbind|Assign|Copy|Dry-run|Choose a master library|<select|<button/);
});

test("Solid and virtual agent control panels can bind or unbind a master library", () => {
  const solid = readFileSync(join(here, "../components/VoiceSelector.tsx"), "utf8");
  const virtual = readFileSync(join(here, "../app/virtual-agents/control/page.tsx"), "utf8");
  const panel = readFileSync(join(here, "../components/AgentTriggersPanel.tsx"), "utf8");
  const patient = readFileSync(join(here, "../app/patients/[id]/PatientDetailClient.tsx"), "utf8");
  assert.match(solid, /AgentTriggersPanel/);
  assert.match(solid, /Triggers/);
  assert.match(solid, /Control for \$\{botName\}/);
  assert.match(solid, /botName/);
  assert.doesNotMatch(solid, /Control ·/);
  assert.doesNotMatch(solid, /agentName/);
  assert.match(virtual, /AgentTriggersPanel/);
  assert.doesNotMatch(patient, /AgentTriggersPanel/);
  assert.match(panel, /Bind/);
  assert.match(panel, /Unbind/);
  assert.match(panel, /Choose a master library/);
  assert.match(panel, /\/assign/);
  assert.match(panel, /\/unassign/);
  assert.match(panel, /Assign/);
  assert.match(panel, /Copy/);
});
