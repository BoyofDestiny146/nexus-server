import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));

test("Command Triggers is in Administration nav", () => {
  const shell = readFileSync(join(here, "../components/AppShell.tsx"), "utf8");
  assert.match(shell, /label="Command Triggers"/);
  assert.match(shell, /href="\/command-triggers"/);
});

test("Command Triggers page supports CRUD, filters, and dry-run test", () => {
  const page = readFileSync(join(here, "../app/command-triggers/page.tsx"), "utf8");
  assert.match(page, /title="Command Triggers"/);
  assert.match(page, /\/admin\/command-triggers/);
  assert.match(page, /Dry-run/);
  assert.match(page, /Filter by integration/);
  assert.match(page, /Filter by agent/);
  assert.match(page, /Filter by device/);
  assert.match(page, /API accepted/);
  assert.match(page, /Player executed/);
});
