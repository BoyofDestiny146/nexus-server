import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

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
});

test("Virtual and solid agent pages include a Triggers section", () => {
  const patient = readFileSync(join(here, "../app/patients/[id]/PatientDetailClient.tsx"), "utf8");
  const virtual = readFileSync(join(here, "../app/virtual-agents/control/page.tsx"), "utf8");
  const panel = readFileSync(join(here, "../components/AgentTriggersPanel.tsx"), "utf8");
  assert.match(patient, /AgentTriggersPanel/);
  assert.match(virtual, /AgentTriggersPanel/);
  assert.match(panel, /Assign/);
  assert.match(panel, /Copy/);
  assert.match(panel, /Assigned/);
  assert.match(panel, /Copied/);
  assert.match(panel, /Agent-specific/);
});
