import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { after, before, test } from "node:test";

const root = path.resolve(import.meta.dirname, "../..");
let temporary, wasm, simdWasm;
async function readScore(folder) {
  return (await readFile(path.join(root, "fixtures", folder, "gestures.events.csv"), "utf8"))
    .trim().split(/\r?\n/).filter(line => !line.startsWith("#")).map(line => line.split(","));
}
const target = path.resolve(root, process.env.CARGO_TARGET_DIR || "target");
before(async () => {
  temporary = await mkdtemp(path.join(tmpdir(), "moonlight-octave-"));
  const build = spawnSync("cargo", ["build", "--release", "-p", "moonlight-offline"], { cwd: root, encoding: "utf8" });
  assert.equal(build.status, 0, build.stderr);
  wasm = await readFile(process.env.MOONLIGHT_SCALAR_WASM || path.join(root, "public/audio/moonlight_wasm.wasm"));
  if (process.env.MOONLIGHT_SIMD_WASM) simdWasm = await readFile(process.env.MOONLIGHT_SIMD_WASM);

});
after(async () => { if (temporary) await rm(temporary, { recursive: true, force: true }); });

for (const [pack, init] of [["middle-octave", "moonlight_octave_init"], ["unison-octave", "moonlight_unison_init"], ["board-octave", "moonlight_board_init"], ["full-keyboard", "moonlight_keyboard_init"], ["external-keyboard", "moonlight_keyboard_init_pack"], ["capture-keyboard", "moonlight_keyboard_init_capture"]]) {
  for (const rate of [44_100, 48_000]) {
    test(`polyphonic ${pack} matches native offline bounce at ${rate} Hz`, async () => {
      const capture = pack === "capture-keyboard";
      const external = capture || pack === "external-keyboard";
      const full = external || pack === "full-keyboard";
      const folder = full ? "physical-keyboard" : "physical-octave";
      const duration = full ? 0.56 : 5;
      const score = await readScore(folder);
      const events = score.map(([tick, type, note, value]) => [Math.round(Number(tick)*rate/48000), type, Number(note), Number(value)]);
      if (pack !== "middle-octave") {
        events.push([Math.round(0.03 * rate), "una_corda", 0, 0.5],
          [Math.round(0.12 * rate), "una_corda", 0, 1], [Math.round(0.40 * rate), "una_corda", 0, 0]);
      }
      if (full) {
        // C4 is down at capture; G4 follows it. Sustain overlaps the latch.
        events.push([Math.round(0.13 * rate), "sostenuto", 0, 1],
          [Math.round(0.45 * rate), "sostenuto", 0, 0]);
        events.sort((a, b) => a[0] - b[0]);
      }
      if (!full && pack !== "middle-octave") {
        for (const [seconds, width] of [[0.20, 0], [0.32, 0.5], [1.05, 2], [1.053, 1.7], [3.0, 1]]) {
          events.push([Math.round(seconds * rate), "unison_width", 0, width]);
        }
        if (pack === "board-octave") {
          events.push([Math.round(0.01 * rate), "silent_key_down", 72, 0],
                      [Math.round(0.92 * rate), "note_off", 72, 0.5]);
          for (const [seconds, amount] of [[0.22, 0], [0.56, 1], [2.04, 0.4], [2.052, 0.8]]) {
            events.push([Math.round(seconds * rate), "board_coupling", 0, amount]);
          }
        }
        events.sort((a, b) => a[0] - b[0]);
      }
      const csv = path.join(temporary, `events-${rate}.csv`);
      await writeFile(csv, events.map(row => row.join(",")).join("\n"));
      const out = path.join(temporary, pack, String(rate));
      const renderer = path.join(target, "release", process.platform === "win32" ? "moonlight-render.exe" : "moonlight-render");
      let modelPath = path.join(root, "fixtures", folder, `${full ? "full-keyboard" : pack}.mlpiano`);
      let packBytes;
      if (external) {
        const original = await readFile(modelPath, "utf8");
        const shapes = Array.from({ length: 88 }, (_, index) => (index - 30) / 64);
        const stiffness = Array.from({ length: 88 }, (_, index) => 70 + 3 * index);
        const counts = Array(88).fill(16);
        counts[0] = 96;
        counts[1] = 32;
        counts[2] = 33;
        const loss = Array.from({ length: 88 }, (_, index) => index / 2);
        const candidate = capture
          ? original.replace(/^board_port_stiffness_n_per_m=.+$/m, "board_port_stiffness_n_per_m=25")
          : original.replace(/^output_gain=.+$/m, "output_gain=0.044")
            .replace(/^board_port_stiffness_n_per_m=.+$/m, `board_port_stiffness_profile_n_per_m=${stiffness.join(",")}`)
            + "\n" + "partial=0.3,0.1\n".repeat(80)
            + `partial_counts=${counts.join(",")}`
            + `\nlow_order_loss_db_per_s=${loss.join(",")}`
            + "\nboard_slope_limit=4"
            + "\ndamper_return=64,0.043,1.08"
            + "\ndamper_return=67,0.043,1.08"
            + "\nsecondary_damper_ratio=64,0.35"
            + "\nhammer_velocity_lift=60,8,8"
            + "\nbridge_compensation=partial-stiffness-v1"
            + "\nboard_pickup=midpoint-velocity-v1"
            + `\nhammer_radiation_mode=705,0.095,0.00014,-0.00008,${shapes.join(",")}\n`;
        assert.notEqual(candidate, original);
        packBytes = Buffer.from(candidate);
        modelPath = path.join(temporary, "candidate.mlpiano");
        await writeFile(modelPath, packBytes);
      }
      const bounce = spawnSync(renderer, ["--model", modelPath, "--events", csv,
        ...(capture ? ["--capture", "inside/xy-cardioid"] : []),
        "--sample-rate", String(rate), "--seed", "17", "--block-size", "128", "--duration", String(duration), "--output-dir", out],
        { cwd: root, encoding: "utf8" });
      assert.equal(bounce.status, 0, bounce.stderr);
      const native = await readFile(path.join(out, full ? "keyboard-reference.wav" : "octave-reference.wav"));
      for (const block of [64, 512]) {
        const scalar = await render(wasm, "scalar", events, rate, block, native, init, duration, packBytes);
        if (simdWasm) {
          const packed = await render(simdWasm, "simd128", events, rate, block, native, init, duration, packBytes);
          let maximum = 0, errorPower = 0, signalPower = 0;
          for (let i = 0; i < scalar.length; i++) {
            const delta = packed[i] - scalar[i];
            maximum = Math.max(maximum, Math.abs(delta));
            errorPower += delta * delta;
            signalPower += scalar[i] * scalar[i];
          }
          const relativeRms = Math.sqrt(errorPower / signalPower);
          assert.ok(maximum <= 2e-6 && relativeRms <= 1e-5, `SIMD128 scalar mismatch: ${maximum}, ${relativeRms}`);
          console.log(JSON.stringify({ pack, rate, block, maxSimdError: maximum, relativeSimdRms: relativeRms }));
        }
      }
    });
  }
}

async function render(module, backend, events, rate, block, native, init, duration, packBytes) {
  const { instance } = await WebAssembly.instantiate(module, {});
  const api = instance.exports;
  if (packBytes) {
    const pointer = api.moonlight_keyboard_pack_buffer(packBytes.length) >>> 0;
    assert.notEqual(pointer, 0);
    new Uint8Array(api.memory.buffer, pointer, packBytes.length).set(packBytes);
  }
  const capture = init === "moonlight_keyboard_init_capture";
  assert.equal(api[init](rate, 17, 0, ...(capture ? [1, 1, 1] : [])), 0);
  const view = new DataView(api.memory.buffer);
  const output = api.moonlight_output_buffer_ptr();
  const eventPtr = api.moonlight_event_buffer_ptr();
  const channels = native.readUInt16LE(22);
  assert.equal(channels, capture || ["moonlight_board_init", "moonlight_keyboard_init", "moonlight_keyboard_init_pack"].includes(init) ? 2 : 1);
  const totalFrames = Math.round(rate * duration);
  assert.equal(native.length, 44 + 2 * channels * totalFrames);
  const pcm = new Float32Array(totalFrames * channels);
  let cursor = 0, peak = 0, maxDifference = 0, activePeak = 0;
  for (let start = 0; start < totalFrames; start += block) {
    const frames = Math.min(block, totalFrames-start);
    let count = 0;
    while (cursor < events.length && events[cursor][0] < start+frames) {
      const [frame, type, note, value] = events[cursor++];
      const ptr = eventPtr + 16*count++;
      view.setUint32(ptr, frame-start, true);
      view.setUint32(ptr+4, {note_on:1, note_off:2, sustain:4, unison_width:5, board_coupling:6, silent_key_down:7, sostenuto:8, una_corda:9}[type], true);
      view.setUint32(ptr+8, note, true);
      view.setFloat32(ptr+12, value, true);
    }
    assert.equal(api.moonlight_process_block(start, 0, frames, count), 0);
    assert.equal(view.buffer, api.memory.buffer);
    activePeak = Math.max(activePeak, view.getUint32(api.moonlight_active_voices_ptr(), true));
    for (let i = 0; i < frames; i++) {
      for (let channel = 0; channel < channels; channel++) {
        const sample = view.getFloat32(output + 4 * (channel * 16384 + i), true);
        assert.ok(Number.isFinite(sample));
        const index = channels * (start + i) + channel;
        pcm[index] = sample;
        const offline = native.readInt16LE(44 + 2 * index)/32767;
        maxDifference = Math.max(maxDifference, Math.abs(sample-offline));
        peak = Math.max(peak, Math.abs(sample));
      }
    }
  }
  assert.equal(cursor, events.length);
  const minPeak = capture ? 0.003 : 0.005;
  assert.ok(activePeak >= 4 && peak > minPeak, `unexpectedly quiet render: activePeak=${activePeak} peak=${peak}`);
  assert.ok(maxDifference <= 0.51/32767, `offline PCM16 quantization bound exceeded: ${maxDifference}`);
  console.log(JSON.stringify({ backend, rate, block, activePeak, peak, maxDifference }));
  return pcm;
}
