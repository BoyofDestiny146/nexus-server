import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));

test("Virtual and Solid Agent control panels include persistent Portal configuration", () => {
  const panel = readFileSync(join(here, "../components/AgentPortalPanel.tsx"), "utf8");
  const solid = readFileSync(join(here, "../components/VoiceSelector.tsx"), "utf8");
  const virtual = readFileSync(join(here, "../app/virtual-agents/control/page.tsx"), "utf8");
  assert.match(solid, /AgentPortalPanel/);
  assert.match(virtual, /AgentPortalPanel/);
  assert.match(panel, /portal-configuration/);
  assert.match(panel, /Authorize Portal information retrieval/);
  assert.match(panel, /Revoke Portal information authorization/);
  assert.match(panel, /Verified association/);
  assert.match(panel, /Global live execution/);
  assert.match(panel, /Portal secret/);
  assert.match(panel, /Configured/);
  assert.doesNotMatch(panel, /NEXUS_PORTAL_INFORMATION_SECRET/);
  assert.match(panel, /Temporary synthetic associations are not saved as resident maps/);
});

test("Settings includes BridgingCare Integration global Portal execution controls", () => {
  const settings = readFileSync(join(here, "../app/settings/page.tsx"), "utf8");
  const panel = readFileSync(join(here, "../components/BridgingCareIntegrationSettings.tsx"), "utf8");
  assert.match(settings, /BridgingCareIntegrationSettings/);
  assert.match(panel, /BridgingCare Integration/);
  assert.match(panel, /Turn Portal Information Execution On/);
  assert.match(panel, /Turn Portal Information Execution Off/);
  assert.match(panel, /API credential/);
  assert.match(panel, /Authorized Agents/);
  assert.match(panel, /Last modified/);
  assert.match(panel, /Administrator/);
  assert.doesNotMatch(panel, /NEXUS_PORTAL_INFORMATION_SECRET/);
});

test("Agent trigger panel can enable or disable assigned libraries and individual triggers", () => {
  const panel = readFileSync(join(here, "../components/AgentTriggersPanel.tsx"), "utf8");
  const library = readFileSync(join(here, "../app/triggers/[id]/TriggerLibraryClient.tsx"), "utf8");
  assert.match(panel, /Disable library/);
  assert.match(panel, /Enable library/);
  assert.match(panel, /toggleAssignedTrigger/);
  assert.match(panel, /\/triggers\/libraries\/\$\{libraryId\}\/items\/\$\{itemId\}/);
  assert.match(library, /\{item.enabled \? "Disable" : "Enable"\}/);
  assert.match(library, /Enabled/);
});
