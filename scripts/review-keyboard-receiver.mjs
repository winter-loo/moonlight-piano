import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFile, writeFile } from "node:fs/promises";

const wasm = await readFile(new URL("../public/audio/moonlight_wasm.wasm", import.meta.url));
const score = await readFile(new URL("../lib/audio/resonance-gestures.json", import.meta.url));
const gesture = JSON.parse(score);
const keyboardModule = await WebAssembly.compile(wasm);
const seed = 17;
const block = 128;

async function measure(rate, hold, connected) {
  const { exports: api } = await WebAssembly.instantiate(keyboardModule);
  assert.equal(api.moonlight_keyboard_init(rate, seed, 0), 0);
  const events = [[0, 6, 0, Number(connected)],
    [gesture.strikeSeconds, 1, gesture.driverNote, gesture.velocity],
    [gesture.releaseSeconds, 2, gesture.driverNote, gesture.releaseVelocity]];
  if (hold) {
    events.push([gesture.silentDownSeconds, 7, gesture.receiverNote, 0],
      [gesture.silentUpSeconds, 2, gesture.receiverNote, 0.5]);
  }
  for (const event of events) event[0] = Math.round(rate * event[0]);
  events.sort((a, b) => a[0] - b[0]);
  const view = new DataView(api.memory.buffer);
  const eventPtr = api.moonlight_event_buffer_ptr();
  const outputPtr = api.moonlight_output_buffer_ptr();
  const length = Math.round(gesture.durationSeconds * rate);
  const pcm = new Float32Array(2 * length);
  let cursor = 0, receiverPeakJ = 0, receiverTailPeakJ = 0, receiverInputJ = 0, balanceErrorJ = 0;
  for (let start = 0; start < length; start += block) {
    const count = Math.min(block, length - start);
    let used = 0;
    while (cursor < events.length && events[cursor][0] < start + count) {
      const [frame, kind, note, value] = events[cursor++];
      const ptr = eventPtr + 16 * used++;
      view.setUint32(ptr, frame - start, true);
      view.setUint32(ptr + 4, kind, true);
      view.setUint32(ptr + 8, note, true);
      view.setFloat32(ptr + 12, value, true);
    }
    assert.equal(api.moonlight_process_block(start, 0, count, used), 0);
    for (let frame = 0; frame < count; frame++) {
      for (let ch = 0; ch < 2; ch++) {
        const sample = view.getFloat32(outputPtr + 4 * (ch * 16384 + frame), true);
        assert.ok(Number.isFinite(sample));
        pcm[2 * (start + frame) + ch] = sample;
      }
    }
    const receiver = api.moonlight_key_snapshot_ptr(gesture.receiverNote);
    const board = api.moonlight_board_snapshot_ptr();
    assert.ok(receiver && board);
    const energy = view.getFloat64(receiver, true);
    receiverPeakJ = Math.max(receiverPeakJ, energy);
    const end = (start + count) / rate;
    if (end >= 0.75 && end < 1.45) receiverTailPeakJ = Math.max(receiverTailPeakJ, energy);
    receiverInputJ = Math.max(receiverInputJ, Math.abs(view.getFloat64(receiver + 16, true)));
    balanceErrorJ = Math.max(balanceErrorJ, Math.abs(view.getFloat64(board + 24, true)));
  }
  assert.equal(cursor, events.length);
  assert.equal(receiverInputJ, 0);
  return { pcm, mechanics: { receiverPeakJ, receiverTailPeakJ, receiverInputJ, balanceErrorJ } };
}

const rows = [];
for (const rate of [44100, 48000]) {
  for (const connected of [false, true]) {
    const damped = await measure(rate, false, connected);
    const held = await measure(rate, true, connected);
    const begin = 2 * Math.round(rate * 0.75), end = 2 * Math.round(rate * 1.45);
    let tailPower = 0, peakDifference = 0;
    for (let i = 0; i < held.pcm.length; i++) {
      const delta = held.pcm[i] - damped.pcm[i];
      peakDifference = Math.max(peakDifference, Math.abs(delta));
      if (i >= begin && i < end) tailPower += delta * delta;
    }
    if (!connected) {
      assert.equal(held.mechanics.receiverPeakJ, 0);
      assert.equal(damped.mechanics.receiverPeakJ, 0);
      assert.equal(peakDifference, 0);
    }
    rows.push({ rate, connected, damped: damped.mechanics, held: held.mechanics,
      peakDifference, tailDifferenceRms: Math.sqrt(tailPower / (end - begin)) });
  }
}
const sha256 = bytes => createHash("sha256").update(bytes).digest("hex");
const report = { wasmSha256: sha256(wasm), gestureSha256: sha256(score), seed,
  blockFrames: block, tailWindowSeconds: [0.75, 1.45], rows };
if (process.argv[2]) await writeFile(process.argv[2], JSON.stringify(report, null, 2) + "\n");
else console.log(JSON.stringify(report, null, 2));
