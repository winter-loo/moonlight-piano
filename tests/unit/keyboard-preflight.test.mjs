import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { runInNewContext } from "node:vm";

const workerSource = await readFile("public/audio/validate-keyboard-pack.js", "utf8");
const processorSource = await readFile("public/audio/physical-c4-worklet.js", "utf8");
const binary = Uint8Array.of(0, 97, 115, 109, 1, 0, 0, 0).buffer;
const pack = Uint8Array.of(78, 10, 13, 0xe7, 0xa7, 0x8b);
const tick = () => new Promise(resolve => setImmediate(resolve));
const stalled = () => new Promise(() => {});

function deadlines(t) {
  const active = new Set();
  t.mock.method(globalThis, "setTimeout", (callback, delay) => {
    assert.ok(Number.isFinite(delay) && delay > 0 && delay <= 2 ** 31 - 1);
    active.add(callback);
    return callback;
  });
  t.mock.method(globalThis, "clearTimeout", callback => active.delete(callback));
  t.after(() => assert.equal(active.size, 0, "leaked startup timer"));
  return () => {
    assert.ok(active.size, "no deadline for a stalled operation");
    for (const expire of [...active]) expire();
  };
}

async function setup(t, name) {
  const { PhysicalC4WorkletEngine, preflightKeyboardPack } = await import(
    `../../lib/audio/physical-c4-worklet-engine.ts?${name}`
  );
  const file = new Blob([pack]);
  const reads = t.mock.method(file, "arrayBuffer");
  const compile = t.mock.method(WebAssembly, "compile");
  const original = { fetch: globalThis.fetch, Worker: globalThis.Worker, AudioWorkletNode: globalThis.AudioWorkletNode };
  t.after(() => {
    for (const [key, value] of Object.entries(original)) {
      if (value === undefined) delete globalThis[key];
      else globalThis[key] = value;
    }
  });
  const calls = [];
  const workers = [];
  const nodes = [];
  const injections = {};
  const fetch = t.mock.fn(async () => ({ ok: true, arrayBuffer: async () => binary.slice(0) }));
  globalThis.fetch = fetch;

  // Use real Module and structuredClone semantics. Only the native exports
  // are simulated, so the test can run without a built engine or a listener.
  function runtime(owner) {
    return {
      async instantiate(input) {
        const compiled = input instanceof WebAssembly.Module;
        if (!compiled) assert.deepEqual(input, binary);
        const memory = { buffer: new ArrayBuffer(196608) };
        const init = (entry, args) => {
          calls.push({ owner, module: compiled, entry, args, bytes: new Uint8Array(memory.buffer, 64, pack.length) });
          return injections.status ?? 0;
        };
        const instance = { exports: {
          memory,
          moonlight_engine_abi_version: () => 8,
          moonlight_keyboard_pack_buffer: length => length === pack.length ? 64 : 0,
          moonlight_keyboard_init_pack: (...args) => init("line", args),
          moonlight_keyboard_init_capture: (...args) => init("mic", args),
          moonlight_capture_move() {},
          moonlight_capture_info: () => 2,
          moonlight_event_buffer_ptr: () => 128,
          moonlight_output_buffer_ptr: () => 1024,
          moonlight_active_voices_ptr: () => 8,
          moonlight_hammer_diagnostics_ptr: () => 256,
          moonlight_keyboard_switch_blockers_ptr: injections.blockersPtr,
          moonlight_process_block: () => 0,
        } };
        return compiled ? instance : { instance };
      },
    };
  }
  function clone(input) {
    if (injections.sendError && input.wasmModule) throw new Error("processor creation failed");
    if (injections.noModule && input.wasmModule) throw new DOMException("cannot clone", "DataCloneError");
    return structuredClone(input);
  }
  globalThis.Worker = class {
    sent = [];
    constructor() { workers.push(this); }
    terminate() { this.terminated = true; }
    postMessage(message) {
      const data = clone(message);
      this.sent.push(data);
      const self = { postMessage: result => {
        this.complete = () => this.onmessage({ data: injections.oldReply ? { ok: true } : structuredClone(result) });
        if (!injections.hold) this.complete();
      } };
      runInNewContext(workerSource, { self, WebAssembly: runtime("worker"), ArrayBuffer });
      if (injections.rejectInput === "all" || (injections.rejectInput && data.wasmModule)) {
        return queueMicrotask(() => self.onmessageerror());
      }
      if (injections.rejectReply) return queueMicrotask(() => this.onmessageerror());
      void self.onmessage({ data });
    }
  };
  globalThis.AudioWorkletNode = class {
    constructor(context, _name, options) {
      const processorOptions = clone(options.processorOptions);
      nodes.push(this);
      let Processor;
      const port = this.port = { postMessage() {} };
      if (injections.holdProcessor) return;
      class AudioWorkletProcessor {
        port = { postMessage(data) { queueMicrotask(() => port.onmessage({ data })); } };
      }
      runInNewContext(processorSource, {
        AudioWorkletProcessor, ArrayBuffer, currentFrame: 0,
        sampleRate: injections.deviceRate ?? context.sampleRate,
        WebAssembly: runtime("worklet"),
        registerProcessor(_id, type) { Processor = type; },
      });
      this.processor = new Processor({ processorOptions });
    }
    connect() { return this; }
    disconnect() { this.disconnected = true; }
  };
  const check = (rate, capture, signal = new AbortController().signal) =>
    preflightKeyboardPack(file, rate, capture, signal);
  const engine = (rate, capture, wasmUrl) => new PhysicalC4WorkletEngine({
    mode: "keyboard", keyboardPack: file, keyboardCapture: capture, wasmUrl,
    context: {
      state: "running", sampleRate: rate, currentTime: 0,
      audioWorklet: { async addModule() { if (injections.holdScript) return stalled(); } },
      createGain: () => ({ gain: {}, disconnect() {} }),
    },
  });
  return { check, engine, calls, workers, nodes, injections, compile, fetch, reads };
}

test("keyboard switch diagnostics sample the latest block and distinguish absent data from zero", async t => {
  const { engine, nodes, injections } = await setup(t, "keyboard-switch-blockers");
  const outputs = [[new Float32Array(128), new Float32Array(128)]];
  for (const pointer of [undefined, 0, 10, 196608, 12]) {
    injections.blockersPtr = pointer === undefined ? undefined : t.mock.fn(() => pointer);
    const piano = engine(48000);
    await piano.start();
    const { processor } = nodes.at(-1);
    assert.equal(piano.snapshot().keyboardSwitchBlockers, undefined);
    const view = new DataView(processor.memory.buffer);
    for (const mask of [1, 6, 24, 31, 0]) {
      for (let block = 0; block < 7; block++) assert.equal(processor.process([], outputs), true);
      view.setUint32(12, mask, true);
      assert.equal(processor.process([], outputs), true);
      await tick();
      assert.equal(piano.snapshot().keyboardSwitchBlockers, pointer === 12 ? mask : undefined);
    }
    if (injections.blockersPtr) assert.equal(injections.blockersPtr.mock.callCount(), 1);
    await piano.dispose();
    assert.equal(piano.snapshot().keyboardSwitchBlockers, undefined);
  }
});

test("verified bytes and compiled module follow the actual playback rate and pickup", async t => {
  const { check, engine, calls, workers, injections, compile, fetch, reads } = await setup(t, "reuse");
  await check(48000);
  const first = engine(48000);
  await first.start();
  await first.dispose();
  await check(48000, "inside/xy-cardioid");
  const next = engine(44100, "inside/xy-cardioid");
  await next.start();
  await next.dispose();
  assert.deepEqual(calls.map(c => [c.owner,c.entry,c.args[0]]), [
    ["worker","line",48000], ["worklet","line",48000],
    ["worker","mic",48000], ["worker","mic",44100], ["worklet","mic",44100],
  ]);
  assert.equal(reads.mock.callCount(), 1);
  assert.equal(fetch.mock.callCount(), 1);
  assert.equal(compile.mock.callCount(), 1);
  assert.ok(workers.every(w => w.terminated));
  for (const call of calls) {
    assert.ok(call.module);
    assert.deepEqual(call.bytes, pack);
    assert.deepEqual(call.args.slice(1), [0x243f6a88, 0x85a308d3, ...(call.entry === "mic" ? [1,1,1] : [])]);
  }
  injections.status = 2;
  await assert.rejects(engine(48000, "audience/spaced-omni").start(), /48000 Hz/);
  assert.equal(calls.at(-1).owner, "worker");
  injections.status = 0;
  await check(44100, "inside/xy-cardioid");
  assert.equal(calls.length, 6, "failed candidate displaced previous approval");
  injections.deviceRate = 48000;
  await assert.rejects(engine(44100, "inside/xy-cardioid").start(), /音频设备或拾音/);
  assert.equal(calls.length, 6, "mismatched worklet initialized");
});

test("canceled checks, stale replies and disposed starts cannot approve a pack", async t => {
  const { check, engine, calls, workers, injections } = await setup(t, "cancel");
  injections.oldReply = true;
  await assert.rejects(check(48000), /校验器/);
  injections.oldReply = false;
  injections.hold = true;
  const attempt = new AbortController();
  const pending = check(48000, undefined, attempt.signal);
  await tick();
  attempt.abort();
  await assert.rejects(pending, { name: "AbortError" });
  workers.at(-1).complete();
  const disposed = engine(48000);
  const starting = disposed.start();
  await tick();
  await disposed.dispose();
  await assert.rejects(starting, /disposed/);
  workers.at(-1).complete();
  injections.hold = false;
  await check(48000);
  assert.equal(workers.length, 4);
  assert.ok(workers.every(w => w.terminated));
  assert.ok(calls.every(c => c.owner === "worker"));
});

test("changed binaries need a fresh check, and a failed download or send does not approve a route", async t => {
  const { check, engine, calls, workers, injections, compile, fetch, reads } = await setup(t, "binary");
  const start = async () => {
    const host = engine(48000, undefined, "/other.wasm");
    try {
      await host.start();
    } finally {
      await host.dispose();
    }
  };
  await check(48000);
  fetch.mock.mockImplementationOnce(async () => ({ ok: false, status: 404 }));
  await assert.rejects(start(), /HTTP 404/);
  injections.sendError = true;
  await assert.rejects(start(), /processor creation failed/);
  injections.sendError = false;
  await start();
  assert.deepEqual(calls.map(c => c.owner), ["worker", "worker", "worklet"]);
  assert.equal(reads.mock.callCount(), 1);
  assert.equal(fetch.mock.callCount(), 3);
  assert.equal(compile.mock.callCount(), 2);
  assert.equal(workers.length, 3);
  assert.ok(workers.every(w => w.terminated));
});

test("a host without module cloning retries with pinned binary bytes", async t => {
  const { check, engine, calls, injections, compile, fetch, reads } = await setup(t, "fallback");
  injections.noModule = true;
  await check(44100);
  const host = engine(44100);
  await host.start();
  await host.dispose();
  assert.deepEqual(calls.map(c => [c.owner,c.module]), [["worker",false], ["worklet",false]]);
  for (const call of calls) assert.deepEqual(call.bytes, pack);
  assert.equal(reads.mock.callCount(), 1);
  assert.equal(fetch.mock.callCount(), 1);
  assert.equal(compile.mock.callCount(), 1);
});

test("one canceled caller exits while another still needs the same pending download and Blob", async t => {
  const { check, fetch, reads, workers } = await setup(t, "detach");
  deadlines(t);
  const download = Promise.withResolvers();
  const read = Promise.withResolvers();
  fetch.mock.mockImplementationOnce(() => download.promise);
  reads.mock.mockImplementationOnce(() => read.promise);
  const canceled = new AbortController();
  const left = check(48000, undefined, canceled.signal);
  const right = check(44100);
  canceled.abort();
  await assert.rejects(left, { name: "AbortError" });
  assert.equal(fetch.mock.calls[0].arguments[1].signal.aborted, false);
  download.resolve({ ok: true, arrayBuffer: async () => binary.slice(0) });
  read.resolve(pack.slice().buffer);
  await right;
  assert.equal(fetch.mock.callCount(), 1);
  assert.equal(reads.mock.callCount(), 1);
  assert.equal(workers.length, 1);
  assert.equal(workers[0].sent[0].route.sampleRate, 44100);
});

test("stalled downloads, file reads and compiles expire, evict and retry", async t => {
  const { check, fetch, reads, compile, workers } = await setup(t, "evict");
  const expire = deadlines(t);
  fetch.mock.mockImplementationOnce(stalled);
  reads.mock.mockImplementationOnce(stalled);
  const first = check(48000);
  expire();
  await assert.rejects(first, /超时/);
  assert.equal(fetch.mock.calls[0].arguments[1].signal.aborted, true);
  compile.mock.mockImplementationOnce(stalled);
  const second = check(48000);
  await tick();
  assert.equal(compile.mock.callCount(), 1);
  expire();
  await assert.rejects(second, /编译音频引擎超时/);
  assert.equal(workers.length, 0);
  await check(48000);
  assert.equal(fetch.mock.callCount(), 3);
  assert.equal(reads.mock.callCount(), 2);
  assert.equal(compile.mock.callCount(), 2);
});

test("only a worker-side module decode error retries once with the same bytes and route", async t => {
  const { check, injections, workers, fetch, reads } = await setup(t, "decode");
  deadlines(t);
  injections.rejectInput = "module";
  await check(48000, "inside/xy-cardioid");
  const [first, retry] = workers[0].sent;
  assert.ok(first.wasmModule instanceof WebAssembly.Module);
  assert.deepEqual(retry, { wasmBytes: binary, bytes: first.bytes, route: first.route });
  injections.rejectInput = "all";
  await assert.rejects(check(44100), /校验器/);
  injections.rejectInput = false;
  injections.rejectReply = true;
  await assert.rejects(check(44100), /校验器/);
  assert.deepEqual(workers.map(w => w.sent.length), [2, 2, 1]);
  assert.ok(workers.every(w => w.terminated));
  assert.equal(fetch.mock.callCount(), 1);
  assert.equal(reads.mock.callCount(), 1);
});

test("timeouts terminate the verifier, release unready worklets and allow a clean restart", async t => {
  const { check, injections, engine, workers, nodes } = await setup(t, "startup");
  const expire = deadlines(t);
  await check(48000);
  injections.hold = true;
  const pending = check(44100);
  await tick();
  expire();
  await assert.rejects(pending, /校验全键盘模型超时/);
  assert.ok(workers.at(-1).terminated);
  workers.at(-1).complete();
  injections.hold = false;
  await check(44100);
  assert.equal(workers.length, 3);
  const host = engine(44100);
  for (const step of ["holdScript", "holdProcessor"]) {
    injections[step] = true;
    const start = host.start();
    await tick();
    expire();
    await assert.rejects(start, /AudioWorklet超时/);
    injections[step] = false;
  }
  assert.equal(nodes.length, 1);
  assert.ok(nodes[0].disconnected);
  assert.equal(nodes[0].port.onmessage, null);
  await host.start();
  await host.dispose();
  assert.equal(nodes.length, 2);
});
