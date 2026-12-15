import {
  validateSoundEngineEvent,
  type SoundEngine,
  type KeyboardCapture,
  type SoundEngineClock,
  type SoundEngineEvent,
  type SoundEngineListener,
  type SoundEngineSnapshot,
  type SoundEngineState,
  type SoundEventTime,
} from "./sound-engine.ts";

function eventFrame(time: SoundEventTime | undefined, clock: SoundEngineClock, lead: number) {
  let frame: number;
  if (time?.kind === "sample-frame") frame = time.frame;
  else if (time?.kind === "audio-time") {
    if (time.seconds < 0) throw new RangeError("Audio time cannot be negative.");
    frame = Math.round(time.seconds * clock.sampleRate);
  } else frame = clock.currentSampleFrame + lead;
  if (!Number.isSafeInteger(frame) || frame < 0) {
    throw new RangeError("Sample frame must be a non-negative safe integer.");
  }
  return frame;
}

export const WORKLET_MODELS = {
  basic: { id: "basic-piano", label: "Rust 基础全键盘", profile: "analytic-basic-piano-worklet" },
  c4: { id: "physical-c4", label: "Rust 物理 C4", profile: "physical-c4-worklet" },
  octave: { id: "physical-octave", label: "Rust 物理八度", profile: "physical-octave-worklet" },
  unison: { id: "physical-unison", label: "Rust 同音弦八度", profile: "physical-unison-worklet" },
  board: { id: "physical-board", label: "Rust 共享音板八度", profile: "physical-board-worklet" },
  keyboard: { id: "physical-keyboard", label: "Rust 物理全键盘", profile: "physical-keyboard-worklet" },
} as const;

type WorkletMode = keyof typeof WORKLET_MODELS;

const DEFAULT_WASM = "/audio/moonlight_wasm.wasm";

type KeyboardCode = { wasmModule: WebAssembly.Module; wasmBytes: ArrayBuffer };
type KeyboardPayload = { wasmModule: WebAssembly.Module } | { wasmBytes: ArrayBuffer };
type KeyboardRoute = { sampleRate: number; capture?: KeyboardCapture; seedLo: number; seedHi: number };
type KeyboardSource = { bytes: Promise<ArrayBuffer>; approved?: { module: WebAssembly.Module; route: KeyboardRoute } };

// Keep the exact checked bytes private. Worker and processor receive structured
// clones, so neither can detach or mutate the snapshot used by a later start.
const keyboardSources = new WeakMap<Blob, KeyboardSource>();
let keyboardCode: { url: string; pending: Promise<KeyboardCode> } | undefined;

function setupTimer(stage: string, expire: (error: Error) => void) {
  return setTimeout(() => expire(new Error(`${stage}超时，请重试。`)), 30_000);
}

// A caller can leave a shared read or compile without canceling another start.
async function waitForShared<T>(operation: Promise<T>, signal: AbortSignal) {
  let abort!: () => void;
  const cancellation = new Promise<never>((_, reject) => {
    abort = () => reject(signal.reason);
    if (signal.aborted) abort();
    else signal.addEventListener("abort", abort);
  });
  try {
    return await Promise.race([operation, cancellation]);
  } finally {
    signal.removeEventListener("abort", abort);
  }
}

async function sharedSetup<T>(stage: string, load: (signal: AbortSignal) => Promise<T>) {
  const controller = new AbortController();
  const timer = setupTimer(stage, error => controller.abort(error));
  try {
    return await waitForShared(load(controller.signal), controller.signal);
  } finally {
    clearTimeout(timer);
  }
}

async function fetchWasm(url: string, assertCurrent?: () => void, signal?: AbortSignal) {
  const response = await fetch(url, { cache: "no-store", signal });
  signal?.throwIfAborted();
  assertCurrent?.();
  if (!response.ok) {
    throw new Error(`Rust WASM unavailable (HTTP ${response.status}). Run npm run audio:wasm first.`);
  }
  return response.arrayBuffer();
}

function compiledKeyboard(url: string) {
  if (keyboardCode?.url === url) return keyboardCode.pending;
  const pending = sharedSetup("下载或编译音频引擎", async signal => {
    const wasmBytes = await fetchWasm(url, undefined, signal);
    signal.throwIfAborted();
    return { wasmBytes, wasmModule: await WebAssembly.compile(wasmBytes) };
  });
  keyboardCode = { url, pending };
  pending.catch(() => {
    if (keyboardCode?.pending === pending) keyboardCode = undefined;
  });
  return pending;
}

// Some hosts can compile WebAssembly but cannot clone a Module into a worklet.
// Only retry a clone failure, with the same binary the verifier instantiated.
function sendCode<T>(code: KeyboardCode, send: (wasm: KeyboardPayload) => T) {
  try {
    return send({ wasmModule: code.wasmModule });
  } catch (error) {
    if (!(error instanceof DOMException) || error.name !== "DataCloneError") throw error;
    return send({ wasmBytes: code.wasmBytes });
  }
}

function sameRoute(a: KeyboardRoute | undefined, b: KeyboardRoute) {
  return !!a && a.sampleRate === b.sampleRate && a.capture === b.capture && a.seedLo === b.seedLo && a.seedHi === b.seedHi;
}

function checkKeyboard(code: KeyboardCode, bytes: ArrayBuffer, route: KeyboardRoute, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    const worker = new Worker("/audio/validate-keyboard-pack.js");
    let sentModule = false;
    const post = (wasm: KeyboardPayload) => {
      sentModule = "wasmModule" in wasm;
      worker.postMessage({ ...wasm, bytes, route });
    };
    const stop = () => {
      sentModule = false;
      clearTimeout(timer);
      signal.removeEventListener("abort", abort);
      worker.terminate();
    };
    const fail = (error: unknown) => {
      stop();
      reject(error);
    };
    const abort = () => fail(signal.reason);
    const timer = setupTimer("校验全键盘模型", fail);
    signal.addEventListener("abort", abort, { once: true });
    const failure = () => fail(new Error("无法运行模型校验器，请刷新后重试。"));
    worker.onerror = failure;
    worker.onmessageerror = failure;
    worker.onmessage = ({ data }) => {
      if (data?.ok === false && data.code === "input-clone-error") {
        if (!sentModule) return failure();
        try {
          post({ wasmBytes: code.wasmBytes });
        } catch (error) {
          fail(error);
        }
        return;
      }
      if (data?.ok === false && typeof data.message === "string") return fail(new Error(data.message));
      if (data?.ok !== true || data.size !== bytes.byteLength || !sameRoute(data.route, route)) return failure();
      stop();
      resolve();
    };
    try {
      sendCode(code, post);
    } catch (error) {
      fail(error);
    }
  });
}

async function keyboardInputs(url: string, file: Blob | undefined, sampleRate: number, capture: KeyboardCapture | undefined, signal: AbortSignal) {
  signal.throwIfAborted();
  const route = { sampleRate, capture, seedLo: 0x243f6a88, seedHi: 0x85a308d3 };
  if (!file) return { code: await waitForShared(compiledKeyboard(url), signal), route, pack: undefined };
  if (!file.size || file.size > 1024 * 1024) throw new Error("模型文件为空或超过 1 MiB。");
  let source = keyboardSources.get(file);
  if (!source) {
    const bytes = sharedSetup("读取模型文件", async () => {
      const pack = await file.arrayBuffer();
      if (pack.byteLength !== file.size) throw new Error("读取模型文件失败，请重新选择。");
      return pack;
    });
    source = { bytes };
    keyboardSources.set(file, source);
    bytes.catch(() => keyboardSources.delete(file));
  }
  const [code, pack] = await waitForShared(Promise.all([compiledKeyboard(url), source.bytes]), signal);
  signal.throwIfAborted();
  if (source.approved?.module !== code.wasmModule || !sameRoute(source.approved.route, route)) {
    await checkKeyboard(code, pack, route, signal);
    signal.throwIfAborted();
    source.approved = { module: code.wasmModule, route };
  }
  return { code, route, pack };
}

export async function preflightKeyboardPack(file: Blob, sampleRate: number, capture: KeyboardCapture | undefined, signal: AbortSignal) {
  await keyboardInputs(DEFAULT_WASM, file, sampleRate, capture, signal);
}

type Options = {
  context?: AudioContext;
  ownsContext?: boolean;
  mode?: WorkletMode;
  keyboardPack?: Blob;
  keyboardCapture?: KeyboardCapture;
  wasmUrl?: string;
  workletUrl?: string;
  outputGain?: number;
};

type HammerTelemetry = {
  forceNewtons: number;
  peakForceNewtons: number;
  compressionMeters: number;
  peakCompressionMeters: number;
  initialVelocityMps: number;
  velocityMps: number;
  contactSeconds: number;
  hammerEnergyJoules: number;
  stringEnergyJoules: number;
  totalEnergyJoules: number;
  dissipatedEnergyJoules: number;
  inputEnergyJoules: number;
  maxEnergyErrorJoules: number;
  contactCount: number;
  inContact: number;
  damperLift: number;
  sustainPosition: number;
  sostenutoPosition: number;
  unaCordaPosition: number;
  endFrame: number;
};

type WorkletMessage =
  | { type: "ready"; memoryBytes: number }
  | { type: "telemetry"; blockSize: number; deadlineRatio: number; memoryBytes: number; underruns: number; lateEvents: number; overflowEvents: number; activeVoices: number; keyboardSwitchBlockers?: number; hammer: HammerTelemetry; capture?: SoundEngineSnapshot["capture"] }
  | ({ type: "board" } & NonNullable<SoundEngineSnapshot["board"]>)
  | { type: "error"; message: string };

export class PhysicalC4WorkletEngine implements SoundEngine {
  readonly id: string;
  readonly label: string;

  private contextValue: AudioContext | null;
  private readonly ownsContext: boolean;
  private readonly hasBoard: boolean;
  private readonly mode: WorkletMode;
  private readonly keyboardPack?: Blob;
  private readonly keyboardCapture?: KeyboardCapture;
  private capture?: SoundEngineSnapshot["capture"];
  private readonly outputGain: number;
  private readonly wasmUrl: string;
  private readonly workletUrl: string;
  private sustain = 0;
  private node: AudioWorkletNode | null = null;
  private processorError: (() => void) | null = null;
  private master: GainNode | null = null;
  private stateValue: SoundEngineState = "idle";
  private listeners = new Set<SoundEngineListener>();
  private lastEventType: SoundEngineEvent["type"] | null = null;
  private lastError: string | null = null;
  private routeVersion = 0;
  private ready = false;
  private initializationPromise: Promise<void> | null = null;
  private rejectPendingInitialization: ((error: Error) => void) | null = null;
  private readonly contextChanges = new Set<AbortController>();
  private detachDeviceListener: (() => void) | null = null;
  private activeVoices = 0;
  private keyboardSwitchBlockers?: number;
  private board?: SoundEngineSnapshot["board"];
  private nextBoardRead = 0;
  private hammer: HammerTelemetry | null = null;
  private telemetry = { blockSize: 0, deadlineRatio: 0, memoryBytes: 0, underruns: 0, lateEvents: 0, overflowEvents: 0 };

  constructor(options: Options = {}) {
    this.mode = options.mode ?? "c4";
    this.keyboardPack = options.keyboardPack;
    this.keyboardCapture = options.keyboardCapture;
    this.hasBoard = this.mode === "board" || this.mode === "keyboard";
    this.outputGain = options.outputGain ?? 1;
    if (!Number.isFinite(this.outputGain) || this.outputGain < 0) throw new RangeError("Invalid output gain.");
    this.wasmUrl = options.wasmUrl ?? DEFAULT_WASM;
    this.workletUrl = options.workletUrl ?? "/audio/physical-c4-worklet.js";
    this.id = WORKLET_MODELS[this.mode].id;
    this.label = WORKLET_MODELS[this.mode].label;
    this.contextValue = options.context ?? null;
    this.ownsContext = options.ownsContext ?? options.context === undefined;
  }

  async start() {
    this.assertUsable();
    this.stateValue = "starting";
    this.emit();
    try {
      const context = this.ensureContext();
      this.assertOpenContext(context);
      if (!this.ready) await this.ensureWorkletReady(context);
      else if (context.state === "suspended") await this.changeContext(context, "running");
      this.assertUsable();
      if (!this.ready || !this.node || this.contextValue !== context || context.state !== "running") {
        throw new Error(this.lastError ?? "Audio graph is no longer running.");
      }
      this.stateValue = "running";
      this.lastError = null;
    } catch (error) {
      if (!this.isDisposed()) {
        this.stateValue = "error";
        this.lastError = errorMessage(error);
        this.emit();
      }
      throw error;
    }
    this.emit();
  }

  async resume() {
    this.assertUsable();
    if (this.contextValue) await this.updatePlayback(this.contextValue, "running");
  }

  async suspend() {
    const context = this.contextValue;
    if (!context || this.isDisposed()) return;
    await this.updatePlayback(context, "suspended");
  }

  private async updatePlayback(context: AudioContext, target: "running" | "suspended") {
    const node = this.node;
    if (!node || !this.ready) return;
    let failure: string | null = null;
    try {
      await this.changeContext(context, target);
    } catch (error) {
      failure = errorMessage(error);
    }
    if (this.isDisposed() || this.contextValue !== context || this.node !== node) return;
    if (context.state === "closed") {
      this.releaseWorkletGraph(node, this.master);
      failure = "Audio context is closed.";
    }
    this.lastError = failure;
    this.stateValue = failure === null ? target : "error";
    this.emit();
  }

  private async changeContext(context: AudioContext, target: "running" | "suspended") {
    if (context.state === target) return;
    if (context.state === "closed") throw new Error("Audio context is closed.");
    const controller = new AbortController();
    this.contextChanges.add(controller);
    const timer = setupTimer("切换音频设备状态", error => controller.abort(error));
    try {
      const operation = target === "running" ? context.resume() : context.suspend();
      await waitForShared(operation, controller.signal);
      controller.signal.throwIfAborted();
      if (context.state !== target) throw new Error(`Audio context is ${context.state}, expected ${target}.`);
    } finally {
      this.contextChanges.delete(controller);
      clearTimeout(timer);
    }
  }

  dispatch(events: SoundEngineEvent | readonly SoundEngineEvent[]) {
    this.assertUsable();
    const node = this.node;
    const context = this.ensureContext();
    this.assertOpenContext(context);
    if (!node || !this.ready) throw new Error("Rust physical C4 WASM is not ready.");
    const batch = Array.isArray(events) ? events : [events];
    const clock = this.clock();
    const frames: number[] = [];

    for (const event of batch) {
      validateSoundEngineEvent(event);
      frames.push(eventFrame(event.time, clock, 256));
      if (event.type === "note-on" || event.type === "note-off" || event.type === "silent-key-down") {
        if (event.type === "silent-key-down" && !this.hasBoard) throw new Error("Silent key depression requires the shared-board octave.");
        if (this.mode === "c4" && event.note !== 60) throw new RangeError("The physical tracer currently supports C4 (MIDI 60) only.");
        if ((this.mode === "board" || this.mode === "octave" || this.mode === "unison") && (event.note < 60 || event.note > 72)) throw new RangeError("The physical octave supports MIDI 60–72.");
        if ((this.mode === "basic" || this.mode === "keyboard") && (event.note < 21 || event.note > 108)) throw new RangeError("The full keyboard supports MIDI 21–108.");
      } else if (event.type === "parameter" && event.parameterId === "unison-width") {
        if ((this.mode !== "unison" && !this.hasBoard) || event.value < 0 || event.value > 2) throw new RangeError("Unison width requires the unison model and a value from 0 to 2.");
      } else if (event.type === "parameter" && event.parameterId === "board-coupling") {
        if (!this.hasBoard || event.value < 0 || event.value > 1) throw new RangeError("Board coupling requires the shared board and a value from 0 to 1.");
      } else if ((event.type === "sostenuto" && this.mode === "basic") || (event.type === "una-corda" && this.mode !== "unison" && !this.hasBoard)) {
        throw new Error(`${event.type} is not yet supported by ${this.label}.`);
      }
    }

    for (const [index, event] of batch.entries()) {
      this.lastEventType = event.type;
      const immediate = !event.time || event.time.kind === "now";
      const frame = frames[index];
      if (event.type === "parameter" && (event.parameterId === "unison-width" || event.parameterId === "board-coupling")) {
        node.port.postMessage({ type: "event", frame, kind: event.parameterId === "board-coupling" ? 6 : 5, note: 0, value: event.value });
        continue;
      }
      if (event.type === "sostenuto" || event.type === "una-corda") {
        node.port.postMessage({ type: "event", frame, kind: event.type === "sostenuto" ? 8 : 9, note: 0, value: event.position });
        continue;
      }
      if (event.type === "sustain") {
        node.port.postMessage({ type: "event", frame, kind: 4, note: 0, value: event.position });
        if (this.mode === "basic") this.sustain = event.position >= 0.5 ? 1 : 0;
        continue;
      }
      if (event.type !== "note-on" && event.type !== "note-off" && event.type !== "silent-key-down") continue;
      node.port.postMessage({
        type: "event",
        frame,
        kind: event.type === "silent-key-down" ? 7 : event.type === "note-on" ? 1 : 2,
        note: event.note,
        sourceId: event.sourceId,
        value: event.type === "silent-key-down" ? 0 : event.type === "note-on" ? event.velocity : event.releaseVelocity,
        immediate,
      });
    }
    this.emit();
  }

  stopAll(time?: SoundEventTime) {
    if (!this.node || this.contextValue?.state === "closed") return;
    const clock = this.clock();
    const frame = eventFrame(time, clock, time ? 0 : 128);
    this.node.port.postMessage({ type: "reset", frame });
    this.sustain = 0;
    this.activeVoices = 0;
    this.emit();
  }

  async handleRouteChange() {
    this.routeVersion += 1;
    this.emit();
  }

  async dispose() {
    if (this.stateValue === "disposed") return;

    this.stateValue = "disposed";
    const rejectInitialization = this.rejectPendingInitialization;
    this.rejectPendingInitialization = null;
    const disposed = new Error("Sound engine was disposed during startup.");
    rejectInitialization?.(disposed);
    for (const change of this.contextChanges) change.abort(disposed);
    this.detachDeviceListener?.();

    this.stopAll();
    const node = this.node;
    const master = this.master;
    if (node || master) this.releaseWorkletGraph(node, master);

    const context = this.contextValue;
    this.contextValue = null;
    this.ready = false;
    this.activeVoices = 0;
    this.emit();
    this.listeners.clear();

    if (context && this.ownsContext && context.state !== "closed") await context.close();
  }

  clock(): SoundEngineClock {
    const context = this.contextValue;
    if (!context) return {
      sampleRate: 0, currentTimeSeconds: 0, currentSampleFrame: 0,
      state: "unavailable", baseLatencySeconds: null, outputLatencySeconds: null,
    };
    const outputLatency = "outputLatency" in context
      ? (context as AudioContext & { outputLatency?: number }).outputLatency ?? null
      : null;
    return {
      sampleRate: context.sampleRate,
      currentTimeSeconds: context.currentTime,
      currentSampleFrame: Math.floor(context.currentTime * context.sampleRate),
      state: context.state,
      baseLatencySeconds: Number.isFinite(context.baseLatency) ? context.baseLatency : null,
      outputLatencySeconds: outputLatency !== null && Number.isFinite(outputLatency) ? outputLatency : null,
    };
  }

  moveMicrophone(coordinate: number, metres: number): void {
    if (this.ready && this.keyboardCapture && this.contextValue?.state !== "closed") {
      this.node?.port.postMessage({ type: "move-microphone", coordinate, metres });
    }
  }

  snapshot(): SoundEngineSnapshot {
    const closed = this.contextValue?.state === "closed" && !this.isDisposed();
    const ready = this.ready && !closed;
    const playback = this.stateValue === "suspended" || this.stateValue === "running";
    const device = this.contextValue?.state;
    const state = ready && playback && (device === "running" || device === "suspended")
      ? device : this.stateValue;
    return {
      id: this.id,
      label: this.label,
      state: closed && state !== "error" ? "closed" : state,
      ready,
      profile: WORKLET_MODELS[this.mode].profile,
      activeVoices: ready ? this.activeVoices : 0,
      keyboardSwitchBlockers: ready ? this.keyboardSwitchBlockers : undefined,
      board: this.board,
      capture: this.capture,
      pedals: { sustain: this.sustain, sostenuto: this.hammer?.sostenutoPosition ?? 0, unaCorda: this.hammer?.unaCordaPosition ?? 0 },
      parameters: {
        blockSize: this.telemetry.blockSize,
        renderDeadlineRatio: this.telemetry.deadlineRatio,
        wasmMemoryBytes: this.telemetry.memoryBytes,
        underruns: this.telemetry.underruns,
        lateEvents: this.telemetry.lateEvents,
        overflowEvents: this.telemetry.overflowEvents,
        ...(this.mode === "c4" && this.hammer ? {
          hammerForceNewtons: this.hammer.forceNewtons,
          hammerPeakForceNewtons: this.hammer.peakForceNewtons,
          hammerPeakCompressionMm: this.hammer.peakCompressionMeters * 1000,
          hammerInitialVelocityMps: this.hammer.initialVelocityMps,
          hammerContactMs: this.hammer.contactSeconds * 1000,
          hammerStringEnergyJoules: this.hammer.stringEnergyJoules,
          hammerTotalEnergyJoules: this.hammer.totalEnergyJoules,
          hammerDissipatedEnergyJoules: this.hammer.dissipatedEnergyJoules,
          hammerInputEnergyJoules: this.hammer.inputEnergyJoules,
          hammerMaxEnergyErrorJoules: this.hammer.maxEnergyErrorJoules,
          hammerContactCount: this.hammer.contactCount,
          hammerInContact: this.hammer.inContact,
          damperLift: this.hammer.damperLift,
          diagnosticEndFrame: this.hammer.endFrame,
        } : {}),
      },
      clock: this.clock(),
      routeVersion: this.routeVersion,
      lastEventType: this.lastEventType,
      lastError: this.lastError,
    };
  }

  subscribe(listener: SoundEngineListener) {
    this.listeners.add(listener);
    listener(this.snapshot());
    return () => this.listeners.delete(listener);
  }

  private ensureContext() {
    if (this.contextValue) return this.contextValue;
    if (typeof window === "undefined" || !window.AudioContext) throw new Error("Web Audio is unavailable.");
    this.contextValue = new window.AudioContext({ latencyHint: "interactive" });
    return this.contextValue;
  }

  private ensureWorkletReady(context: AudioContext) {
    if (this.ready) return Promise.resolve();
    if (this.initializationPromise) return this.initializationPromise;

    const pending = this.initializeWorklet(context);
    const tracked = pending.finally(() => {
      if (this.initializationPromise === tracked) {
        this.initializationPromise = null;
      }
    });
    this.initializationPromise = tracked;
    return tracked;
  }

  private watchDevice(context: AudioContext) {
    const detach = () => {
      context.removeEventListener?.("statechange", changed);
      if (this.detachDeviceListener === detach) this.detachDeviceListener = null;
    };
    const changed = () => {
      if (this.detachDeviceListener !== detach || this.contextValue !== context || this.isDisposed()) return;
      if (context.state === "closed") {
        const closed = new Error("Audio context is closed.");
        this.rejectPendingInitialization?.(closed);
        for (const change of this.contextChanges) change.abort(closed);
        this.releaseWorkletGraph(this.node, this.master);
        detach();
        this.emit();
      } else if (this.ready) {
        this.emit();
      }
    };
    this.detachDeviceListener = detach;
    context.addEventListener?.("statechange", changed);
    return detach;
  }

  private async initializeWorklet(context: AudioContext) {
    if (!context.audioWorklet || typeof AudioWorkletNode === "undefined") {
      throw new Error("AudioWorklet is unavailable in this browser.");
    }

    let rejectCancellation: ((error: Error) => void) | null = null;
    let cancelled = false;
    const cancellation = new Promise<never>((_resolve, reject) => {
      rejectCancellation = reject;
    });
    const preflight = this.mode === "keyboard" ? new AbortController() : null;
    const cancelInitialization = (error: Error) => {
      if (cancelled) return;
      cancelled = true;
      rejectCancellation?.(error);
      preflight?.abort(error);
    };
    const waitFor = <T>(operation: Promise<T>) => Promise.race([operation, cancellation]);
    const assertCurrent = () => {
      if (this.isDisposed() || this.contextValue !== context) {
        throw new Error("Sound engine was disposed during startup.");
      }
      if (context.state === "closed") throw new Error("Audio context is closed.");
    };

    this.rejectPendingInitialization = cancelInitialization;
    const detach = this.watchDevice(context);

    let node: AudioWorkletNode | null = null;
    let master: GainNode | null = null;
    let startupTimer: ReturnType<typeof setTimeout> | undefined;

    try {
      const input = preflight ? await waitFor(keyboardInputs(
        this.wasmUrl, this.keyboardPack, context.sampleRate, this.keyboardCapture, preflight.signal,
      )) : { code: { wasmBytes: await waitFor(fetchWasm(this.wasmUrl, assertCurrent)) }, pack: undefined, route: undefined };
      assertCurrent();

      if (preflight) startupTimer = setupTimer("启动全键盘 AudioWorklet", cancelInitialization);
      await waitFor(context.audioWorklet.addModule(this.workletUrl));
      assertCurrent();

      const makeNode = (wasm: KeyboardPayload) =>
        new AudioWorkletNode(context, this.mode === "basic" ? "moonlight-basic-piano" : "moonlight-physical-c4", {
          numberOfInputs: 0,
          numberOfOutputs: 1,
          outputChannelCount: [this.mode === "basic" || this.hasBoard ? 2 : 1],
          processorOptions: {
            ...wasm, mode: this.mode, keyboardPack: input.pack, keyboardCapture: this.keyboardCapture,
            ...(input.route ? { keyboardRoute: input.route } : {}),
          },
        });
      const createdNode = "wasmModule" in input.code ? sendCode(input.code, makeNode) : makeNode(input.code);
      node = createdNode;
      const createdMaster = context.createGain();
      master = createdMaster;
      // Lab calibration is intentionally outside the Rust model so A/B loudness can be adjusted
      // without changing the physical state or offline-reference numerics.
      createdMaster.gain.value = this.outputGain;
      createdNode.connect(createdMaster).connect(context.destination);
      this.node = createdNode;
      this.master = createdMaster;

      const ready = new Promise<void>((resolve, reject) => {
        let settled = false;

        const resolveOnce = () => {
          if (settled) return;
          settled = true;
          resolve();
        };

        const rejectOnce = (error: Error) => {
          if (settled) return;
          settled = true;
          reject(error);
        };

        const isCurrentInitialization = () => (
          !this.isDisposed()
          && this.node === createdNode
          && this.contextValue === context
        );

        const failInitialization = (message: string) => {
          if (!isCurrentInitialization()) {
            this.releaseWorkletGraph(createdNode, createdMaster);
            rejectOnce(new Error("Sound engine was disposed during startup."));
            return;
          }
          const error = new Error(message);
          if (this.rejectPendingInitialization === cancelInitialization) cancelInitialization(error);
          for (const change of this.contextChanges) change.abort(error);
          this.ready = false;
          this.releaseWorkletGraph(createdNode, createdMaster);
          this.stateValue = "error";
          this.lastError = message;
          this.emit();
          rejectOnce(error);
        };

        createdNode.port.onmessage = (event: MessageEvent<WorkletMessage>) => {
          const message = event.data;
          if (message.type === "ready") {
            if (!isCurrentInitialization()) {
              rejectOnce(new Error("Sound engine was disposed during startup."));
              return;
            }
            this.keyboardSwitchBlockers = undefined;
            this.telemetry.memoryBytes = message.memoryBytes;
            resolveOnce();
            return;
          }
          if (message.type === "board") {
            if (!isCurrentInitialization()) return;
            this.board = message;
            this.emit();
            return;
          }
          if (message.type === "telemetry") {
            if (!isCurrentInitialization()) return;
            if (this.hasBoard && performance.now() >= this.nextBoardRead) {
              this.nextBoardRead = performance.now() + 200;
              createdNode.port.postMessage({ type: "read-board" });
            }
            this.telemetry = message;
            this.hammer = message.hammer;
            this.capture = message.capture;
            if (this.mode !== "basic") this.sustain = message.hammer.sustainPosition;
            this.activeVoices = message.activeVoices;
            if (this.mode === "keyboard") this.keyboardSwitchBlockers = message.keyboardSwitchBlockers;
            this.emit();
            return;
          }
          failInitialization(message.message);
        };

        this.processorError = () => {
          failInitialization("AudioWorklet processor failed.");
        };
        createdNode.addEventListener("processorerror", this.processorError);
      });

      await waitFor(ready);
      assertCurrent();
      if (context.state === "suspended") await waitFor(context.resume());
      assertCurrent();
      if (this.node !== createdNode) throw new Error(this.lastError ?? "Audio graph was replaced.");
      if (context.state !== "running") throw new Error(`Audio context is ${context.state}, expected running.`);
      this.ready = true;
    } catch (error) {
      detach();
      if (node || master) this.releaseWorkletGraph(node, master);
      this.ready = false;
      throw error;
    } finally {
      if (startupTimer !== undefined) clearTimeout(startupTimer);
      if (this.rejectPendingInitialization === cancelInitialization) {
        this.rejectPendingInitialization = null;
      }
    }
  }

  private assertOpenContext(context: AudioContext) {
    if (context.state !== "closed") return;
    this.releaseWorkletGraph(this.node, this.master);
    throw new Error("Audio context is closed.");
  }

  private releaseWorkletGraph(node: AudioWorkletNode | null, master: GainNode | null) {
    if (node) {
      node.port.onmessage = null;
      if (this.node === node && this.processorError) {
        node.removeEventListener("processorerror", this.processorError);
        this.processorError = null;
      }
      try {
        node.disconnect();
      } catch {
        // The graph may already have been disconnected by another lifecycle path.
      }
      if (this.node === node) {
        this.detachDeviceListener?.();
        this.node = null;
        this.ready = false;
      }
    }
    if (master) {
      try {
        master.disconnect();
      } catch {
        // The graph may already have been disconnected by another lifecycle path.
      }
      if (this.master === master) this.master = null;
    }
  }

  private isDisposed() {
    return this.stateValue === "disposed";
  }

  private assertUsable() {
    if (this.isDisposed() || this.stateValue === "closed") throw new Error("Sound engine is disposed.");
  }

  private emit() {
    const snapshot = this.snapshot();
    for (const listener of this.listeners) listener(snapshot);
  }
}

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : String(error);
}
