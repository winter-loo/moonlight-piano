import assert from "node:assert/strict";
import test from "node:test";
import { PracticeTransport } from "../../lib/engine/transport.ts";

function device(t, initial = "running", firstResume) {
  const previous = globalThis.AudioContext;
  globalThis.AudioContext = class {
    currentTime = 4;
    state = initial;
    async resume() {
      if (firstResume) {
        const attempt = firstResume;
        firstResume = null;
        return attempt();
      }
      this.state = "running";
    }
    async suspend() { this.state = "suspended"; }
    async close() { this.state = "closed"; }
  };
  t.after(() => {
    if (previous === undefined) delete globalThis.AudioContext;
    else globalThis.AudioContext = previous;
  });
}

const config = { bpm: 120, countInBeats: 2, totalBeats: 8 };

test("the lab follows the sample clock throughout count-in, playback, pause and completion", async t => {
  device(t);
  const transport = new PracticeTransport({ ...config, clock: "audio" });
  const context = await transport.start();
  assert.equal(transport.startTime, 5);
  assert.equal(transport.beat(), -2);
  assert.equal(transport.snapshot().state, "count-in");
  context.currentTime = 6.25;
  assert.equal(transport.snapshot().beat, 2.5);
  assert.equal(transport.snapshot().state, "playing");
  await transport.pause();
  assert.equal(transport.snapshot().state, "paused");
  await transport.resume();
  assert.equal(transport.snapshot().beat, 2.5);
  assert.equal(transport.snapshot().state, "playing");
  context.currentTime = 9;
  assert.equal(transport.snapshot().state, "completed");
  await context.suspend();
  assert.equal(transport.snapshot().state, "completed");
  await context.close();
  assert.equal(transport.snapshot().state, "stopped");
  await transport.stop();
});

for (const outcome of ["pending", "rejected"]) {
  test(`a ${outcome} autoplay request does not block engine startup or fake a running device`, { timeout: 1000 }, async t => {
    device(t, "suspended", () => outcome === "pending" ? new Promise(() => {}) : Promise.reject(new Error("autoplay")));
    const transport = new PracticeTransport({ ...config, clock: "audio" });
    const context = await transport.start();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(transport.snapshot().state, "paused");
    assert.equal(transport.beat(), -2);
    await context.resume();
    assert.equal(transport.snapshot().state, "count-in");
    await transport.stop();
  });
}

test("the practice transport keeps the performance clock by default", async t => {
  device(t);
  let now = 1000;
  t.mock.method(performance, "now", () => now);
  const transport = new PracticeTransport(config);
  const context = await transport.start();
  now += 1500;
  assert.equal(context.currentTime, 4);
  assert.equal(transport.beat(), 1);
  await transport.pause();
  now += 4000;
  assert.equal(transport.beat(), 1);
  await transport.resume();
  now += 500;
  assert.equal(transport.beat(), 2);
  await transport.stop();
});
