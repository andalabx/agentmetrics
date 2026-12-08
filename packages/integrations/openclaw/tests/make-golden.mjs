// Regenerate the golden file after an intentional change to what the collector sends:
//   node tests/make-golden.mjs
import { writeFileSync } from "node:fs";
import { runScenario } from "./scenario.js";

writeFileSync(
  new URL("./golden-events.json", import.meta.url),
  `${JSON.stringify(runScenario(), null, 2)}\n`
);
console.log("wrote golden-events.json");
