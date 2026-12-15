// Run with Node 24: node tests/resultSweep.mjs
import assert from "node:assert/strict";
import { animateResult } from "../src/lib/resultSweep.ts";

const motion = Object.assign(new EventTarget(), { matches: false });
const document = Object.assign(new EventTarget(), { hidden: false });
let scheduled;
Object.assign(globalThis, {
  document,
  window: { matchMedia: () => motion },
  performance: { now: () => 0 },
  requestAnimationFrame: (fn) => { scheduled = fn; return 1; },
  cancelAnimationFrame: () => { scheduled = undefined; },
});

const count = { textContent: "" };
const path = { style: {}, setAttribute: (name, value) => { path[name] = value; } };
const beats = [];
const start = () => animateResult(path, count, 85, style => beats.push(style));
start();
assert.equal(count.textContent, "0");
assert.equal(path.style.visibility, "hidden");
let previous = 0;
for (let t = 0; t <= 1500; t += 10) {
  scheduled(t);
  const current = Number(count.textContent);
  assert.ok(current >= previous && current <= 85);
  assert.ok(Math.abs(current - (100 - Number(path["stroke-dashoffset"]))) < 1);
  if (t === 750) assert.equal(current, 42);
  if (t < 1500) assert.ok(current < 85);
  previous = current;
}
assert.equal(count.textContent, "85");
assert.equal(path["stroke-dashoffset"], "15");
assert.equal(scheduled, undefined);
assert.deepEqual(beats, [...Array(3).fill("soft"), ...Array(7).fill("light"), "medium", "medium"]);

beats.length = 0;
const stop = start();
scheduled(1050);
assert.deepEqual(beats, ["light"]); // No catch-up burst.
stop();
assert.equal(scheduled, undefined);
start();
document.dispatchEvent(new Event("visibilitychange"));
assert.equal(scheduled, undefined);
assert.equal(count.textContent, "85");
start();
motion.matches = true;
motion.dispatchEvent(new Event("change"));
assert.equal(scheduled, undefined);
start();
assert.equal(scheduled, undefined);
assert.equal(count.textContent, "85");
assert.deepEqual(beats, ["light"]);
console.log("PASS result sweep, haptic cadence, frame drops, cancellation and reduced motion");
