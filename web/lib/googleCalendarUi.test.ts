import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const integrations = readFileSync(
  join(here, "../components/ClientIntegrations.tsx"),
  "utf8",
);

test("Google Calendar connect and disconnect call the live integration routes", () => {
  assert.match(integrations, /\/agent\/\$\{agentId\}\/integrations\/google-calendar/);
  assert.match(integrations, /icalUrl: pasted/);
  assert.match(integrations, /normalizeIcalPaste/);
  assert.match(integrations, /disconnect\("google_calendar"\)/);
  assert.match(integrations, /Connect calendar/);
});

test("disconnect surfaces API errors instead of failing silently", () => {
  const start = integrations.indexOf("async function disconnect");
  const end = integrations.indexOf("async function copyCredentials");
  assert.ok(start >= 0 && end > start);
  const block = integrations.slice(start, end);
  assert.match(block, /catch \(e\)/);
  assert.match(block, /Could not disconnect this connection/);
});
