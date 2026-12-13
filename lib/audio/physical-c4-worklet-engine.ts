import {
  resolveEventTimeSeconds,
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

export const WORKLET_MODELS = {
  basic: { id: "basic-piano", label: "Rust 基础全键盘", profile: "analytic-basic-piano-worklet" },
  c4: { id: "physical-c4", label: "Rust 物理 C4", profile: "physical-c4-worklet" },
  octave: { id: "physical-octave", label: "Rust 物理八度", profile: "physical-octave-worklet" },
  unison: { id: "physical-unison", label: "Rust 同音弦八度", profile: "physical-unison-worklet" },
  board: { id: "physical-board", label: "Rust 共享音板八度", profile: "physical-board-worklet" },
  keyboard: { id: "physical-keyboard", label: "Rust 物理全键盘", profile: "physical-keyboard-worklet" },
} as const;

type WorkletMode = keyof typeof WORKLET_MODELS;

const PARAMETER_KINDS = new Map([
  ["unison-width", 5],
  ["board-coupling", 6],
  ["mechanical-level", 10],
  ["mechanical-wear", 11],
]);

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
  | { type: "telemetry"; blockSize: number; deadlineRatio: number; memoryBytes: number; underruns: number; lateEvents: number; overflowEvents: number; activeVoices: number; hammer: HammerTelemetry; capture?: SoundEngineSnapshot["capture"] }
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
  private master: GainNode | null = null;
  private stateValue: SoundEngineState = "idle";
  private listeners = new Set<SoundEngineListener>();
  private lastEventType: SoundEngineEvent["type"] | null = null;
  private lastError: string | null = null;
  private routeVersion = 0;
  private ready = false;
  private initializationPromise: Promise<void> | null = null;
  private rejectPendingInitialization: ((error: Error) => void) | null = null;
  private activeVoices = 0;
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
    this.wasmUrl = options.wasmUrl ?? "/audio/moonlight_wasm.wasm";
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
      if (!this.ready) await this.ensureWorkletReady(context);
      if (context.state === "suspended") await context.resume();
      this.stateValue = context.state === "running" ? "running" : "suspended";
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
    const context = this.ensureContext();
    try {
      if (context.state === "suspended") await context.resume();
      this.stateValue = context.state === "running" ? "running" : "suspended";
      this.lastError = null;
    } catch (error) {
      this.stateValue = "error";
      this.lastError = errorMessage(error);
    }
    this.emit();
  }

  async suspend() {
    const context = this.contextValue;
    if (!context || context.state === "closed") return;
    try {
      if (context.state === "running") await context.suspend();
      this.stateValue = "suspended";
    } catch (error) {
      this.lastError = errorMessage(error);
      this.stateValue = "error";
    }
    this.emit();
  }

  dispatch(events: SoundEngineEvent | readonly SoundEngineEvent[]) {
    this.assertUsable();
    const node = this.node;
    const context = this.ensureContext();
    if (!node || !this.ready) throw new Error("Rust physical C4 WASM is not ready.");
    const batch = Array.isArray(events) ? events : [events];
    const clock = this.clock();
    const leadFrames = 256;

    for (const event of batch) {
      validateSoundEngineEvent(event);
      if (event.type === "note-on" || event.type === "note-off" || event.type === "silent-key-down") {
        if (event.type === "silent-key-down" && !this.hasBoard) throw new Error("Silent key depression requires the shared-board octave.");
        if (this.mode === "c4" && event.note !== 60) throw new RangeError("The physical tracer currently supports C4 (MIDI 60) only.");
        if ((this.mode === "board" || this.mode === "octave" || this.mode === "unison") && (event.note < 60 || event.note > 72)) throw new RangeError("The physical octave supports MIDI 60–72.");
        if ((this.mode === "basic" || this.mode === "keyboard") && (event.note < 21 || event.note > 108)) throw new RangeError("The full keyboard supports MIDI 21–108.");
      } else if (event.type === "parameter" && event.parameterId === "unison-width") {
        if ((this.mode !== "unison" && !this.hasBoard) || event.value < 0 || event.value > 2) throw new RangeError("Unison width requires the unison model and a value from 0 to 2.");
      } else if (event.type === "parameter" && event.parameterId === "board-coupling") {
        if (!this.hasBoard || event.value < 0 || event.value > 1) throw new RangeError("Board coupling requires the shared board and a value from 0 to 1.");
      } else if (event.type === "parameter" && (event.parameterId === "mechanical-level" || event.parameterId === "mechanical-wear")) {
        if (this.mode !== "keyboard" || event.value < 0 || event.value > 1) throw new RangeError("Mechanical controls require the full physical keyboard and a value from 0 to 1.");
      } else if ((event.type === "sostenuto" && this.mode === "basic") || (event.type === "una-corda" && this.mode !== "unison" && !this.hasBoard)) {
        throw new Error(`${event.type} is not yet supported by ${this.label}.`);
      }
    }

    for (const event of batch) {
      this.lastEventType = event.type;
      const immediate = !event.time || event.time.kind === "now";
      const nominal = Math.round(resolveEventTimeSeconds(event.time, clock) * context.sampleRate);
      const frame = immediate ? Math.max(nominal, clock.currentSampleFrame + leadFrames) : nominal;
      if (event.type === "parameter") {
        const kind = PARAMETER_KINDS.get(event.parameterId);
        if (kind !== undefined) node.port.postMessage({ type: "event", frame, kind, note: 0, value: event.value });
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
    if (!this.node) return;
    const clock = this.clock();
    const frame = time
      ? Math.round(resolveEventTimeSeconds(time, clock) * Math.max(clock.sampleRate, 1))
      : clock.currentSampleFrame + 128;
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
    rejectInitialization?.(new Error("Sound engine was disposed during startup."));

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
    if (this.ready && this.keyboardCapture) this.node?.port.postMessage({ type: "move-microphone", coordinate, metres });
  }

  snapshot(): SoundEngineSnapshot {
    return {
      id: this.id,
      label: this.label,
      state: this.stateValue,
      ready: this.ready,
      profile: WORKLET_MODELS[this.mode].profile,
      activeVoices: this.activeVoices,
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

  private async initializeWorklet(context: AudioContext) {
    if (!context.audioWorklet || typeof AudioWorkletNode === "undefined") {
      throw new Error("AudioWorklet is unavailable in this browser.");
    }

    let rejectCancellation: ((error: Error) => void) | null = null;
    let cancelled = false;
    const cancellation = new Promise<never>((_resolve, reject) => {
      rejectCancellation = reject;
    });
    const cancelInitialization = (error: Error) => {
      if (cancelled) return;
      cancelled = true;
      rejectCancellation?.(error);
    };
    const waitFor = <T>(operation: Promise<T>) => Promise.race([operation, cancellation]);
    const assertCurrent = () => {
      if (this.isDisposed() || this.contextValue !== context) {
        throw new Error("Sound engine was disposed during startup.");
      }
    };

    this.rejectPendingInitialization = cancelInitialization;

    let node: AudioWorkletNode | null = null;
    let master: GainNode | null = null;

    try {
      const response = await waitFor(fetch(this.wasmUrl, { cache: "no-store" }));
      assertCurrent();
      if (!response.ok) {
        throw new Error(`Rust WASM unavailable (HTTP ${response.status}). Run npm run audio:wasm first.`);
      }

      const wasmBytes = await waitFor(response.arrayBuffer());
      assertCurrent();
      if (this.mode === "keyboard" && this.keyboardPack && this.keyboardPack.size > 1024 * 1024) {
        throw new Error("全键盘模型文件超过 1 MiB。");
      }
      const keyboardPack = this.mode === "keyboard" && this.keyboardPack
        ? await waitFor(this.keyboardPack.arrayBuffer()) : undefined;
      assertCurrent();

      await waitFor(context.audioWorklet.addModule(this.workletUrl));
      assertCurrent();

      const createdNode = new AudioWorkletNode(context, this.mode === "basic" ? "moonlight-basic-piano" : "moonlight-physical-c4", {
        numberOfInputs: 0,
        numberOfOutputs: 1,
        outputChannelCount: [this.mode === "basic" || this.hasBoard ? 2 : 1],
        processorOptions: { wasmBytes, mode: this.mode, keyboardPack, keyboardCapture: this.keyboardCapture },
      });
      const createdMaster = context.createGain();
      node = createdNode;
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
          this.ready = false;
          this.releaseWorkletGraph(createdNode, createdMaster);
          this.stateValue = "error";
          this.lastError = message;
          this.emit();
          rejectOnce(new Error(message));
        };

        createdNode.port.onmessage = (event: MessageEvent<WorkletMessage>) => {
          const message = event.data;
          if (message.type === "ready") {
            if (!isCurrentInitialization()) {
              rejectOnce(new Error("Sound engine was disposed during startup."));
              return;
            }
            this.ready = true;
            this.telemetry.memoryBytes = message.memoryBytes;
            this.stateValue = context.state === "running" ? "running" : "suspended";
            this.lastError = null;
            this.emit();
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
            this.emit();
            return;
          }
          failInitialization(message.message);
        };

        createdNode.onprocessorerror = () => {
          failInitialization("AudioWorklet processor failed.");
        };
      });

      await waitFor(ready);
    } catch (error) {
      if (node || master) this.releaseWorkletGraph(node, master);
      this.ready = false;
      throw error;
    } finally {
      if (this.rejectPendingInitialization === cancelInitialization) {
        this.rejectPendingInitialization = null;
      }
    }
  }

  private releaseWorkletGraph(node: AudioWorkletNode | null, master: GainNode | null) {
    if (node) {
      node.port.onmessage = null;
      node.onprocessorerror = null;
      try {
        node.disconnect();
      } catch {
        // The graph may already have been disconnected by another lifecycle path.
      }
      if (this.node === node) this.node = null;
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
