import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runScenario } from "./scenario.js";

test("the collector still produces exactly the golden events", () => {
  const golden = JSON.parse(readFileSync(new URL("./golden-events.json", import.meta.url), "utf8"));
  assert.deepEqual(JSON.parse(JSON.stringify(runScenario())), golden);
});
