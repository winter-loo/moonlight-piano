"use client";

import resonance from "../../../lib/audio/resonance-gestures.json";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, Pause, Play, Pulse, Stop } from "@phosphor-icons/react";

import {
  BROWSER_SOUND_ENGINES,
  createBrowserSoundEngine,
  type BrowserSoundEngineId,
} from "@/lib/audio/engine-registry";
import { scheduleMetronome } from "@/lib/audio/scheduler";
import { createC4VelocitySweep, type C4SweepKind } from "@/lib/audio/c4-velocity-sweep";
import { PhysicalC4WorkletEngine, preflightKeyboardPack } from "@/lib/audio/physical-c4-worklet-engine";
import comparison from "@/lib/audio/unison-comparison.json";
import { NOW, atSampleFrame, type KeyboardCapture, type SoundEngine, type SoundEngineSnapshot } from "@/lib/audio/sound-engine";
import { PracticeTransport, type TransportSnapshot } from "@/lib/engine/transport";
import { mariageAmourContent } from "@/lib/music/content/mariage-amour";
import { beatsToSeconds } from "@/lib/music/tempo";

type DamperGesture = "release" | "repeat" | "half" | "repedal";
type ActionGesture = "slow-repeat" | "fast-repeat" | "slow-release" | "fast-release";

type LogEntry = {
  id: number;
  source: string;
  beat: number;
  performanceTime: number;
  audioTime: number;
  dispatchDelay: number;
};

const EMPTY_SNAPSHOT: TransportSnapshot = { state: "idle", beat: -1, audioTime: 0, performanceTime: 0 };

const comparisonGains: Readonly<Record<string, Readonly<Record<string, number>>>> = comparison.gains;

function keyboardSwitchStatus(mask?: number) {
  if (mask === undefined || !Number.isInteger(mask) || mask < 0 || mask > 31) return "换琴条件未知。";
  if (mask === 0) return "上次检测时没有按住琴键、踩住踏板或持续调整参数。";
  const reasons = [
    (mask & 1) && "琴键按下（含静默按键）",
    (mask & 2) && "延音踏板",
    (mask & 4) && "选择延音踏板",
    (mask & 8) && "弱音踏板",
    (mask & 16) && "同音弦宽度或音板耦合自动化（重置后解除）",
  ].filter(Boolean).join("、");
  return `上次检测到${reasons}，需要延后换琴。`;
}

export function EngineLab() {
  const transportRef = useRef<PracticeTransport | null>(null);
  const comparisonRef = useRef<PhysicalC4WorkletEngine | null>(null);
  const engineRef = useRef<SoundEngine | null>(null);
  const unsubscribeEngineRef = useRef<(() => void) | null>(null);
  const rafRef = useRef<number | null>(null);
  const logSerialRef = useRef(0);
  const labAttemptRef = useRef(0);
  const releaseTimersRef = useRef<number[]>([]);
  const frameWindowRef = useRef({ startedAt: 0, lastAt: 0, frames: 0, largestGap: 0 });
  const [selectedEngineId, setSelectedEngineId] = useState<BrowserSoundEngineId>("basic-piano");
  const [keyboardPack, setKeyboardPack] = useState<File>();
  const [keyboardCapture, setKeyboardCapture] = useState<KeyboardCapture>();
  const packCheckRef = useRef<AbortController | null>(null);
  const cancelRestartRef = useRef<(() => void) | null>(null);
  const [checkingPack, setCheckingPack] = useState(false);
  const isPhysicalKeyboard = selectedEngineId === "physical-keyboard";
  const supportsUnaCorda = selectedEngineId !== "basic-piano" && selectedEngineId !== "physical-c4" && selectedEngineId !== "physical-octave";
  const isOctave = selectedEngineId === "physical-board" || selectedEngineId === "physical-octave" || selectedEngineId === "physical-unison";
  const [snapshot, setSnapshot] = useState(EMPTY_SNAPSHOT);
  const [engineSnapshot, setEngineSnapshot] = useState<SoundEngineSnapshot | null>(null);
  const [startupError, setStartupError] = useState<string | null>(null);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [frameHealth, setFrameHealth] = useState({ fps: 0, largestGap: 0 });
  const pedals = engineSnapshot?.pedals ?? { sustain: 0, sostenuto: 0, unaCorda: 0 };
  const [unisonWidth, setUnisonWidth] = useState(1);
  const [chosenNote, setChosenNote] = useState(60);
  const canChooseKey = isOctave || isPhysicalKeyboard;
  const octaveNote = isOctave ? Math.max(60, Math.min(72, chosenNote)) : chosenNote;
  const [velocity, setVelocity] = useState(0.6);
  const [velocitySweep, setVelocitySweep] = useState<ReturnType<typeof createC4VelocitySweep> | null>(null);

  const cancelComparison = useCallback(() => {
    const previous = comparisonRef.current;
    comparisonRef.current = null;
    if (previous) void previous.dispose();
  }, []);

  const disposeEngine = useCallback(async () => {
    cancelComparison();
    releaseTimersRef.current.forEach((timer) => window.clearTimeout(timer));
    releaseTimersRef.current = [];
    setVelocitySweep(null);

    const unsubscribe = unsubscribeEngineRef.current;
    unsubscribeEngineRef.current = null;
    unsubscribe?.();

    const engine = engineRef.current;
    engineRef.current = null;
    setEngineSnapshot(null);

    if (engine) await engine.dispose();
  }, [cancelComparison]);

  const activateEngine = useCallback(async (id: BrowserSoundEngineId, context: AudioContext) => {
    await disposeEngine();
    const engine = createBrowserSoundEngine(id, {
      context, ownsContext: false, keyboardPack: id === "physical-keyboard" ? keyboardPack : undefined,
      keyboardCapture: id === "physical-keyboard" ? keyboardCapture : undefined,
    });
    engineRef.current = engine;
    unsubscribeEngineRef.current = engine.subscribe(setEngineSnapshot);
    await engine.start();
    if (engineRef.current === engine) setUnisonWidth(1);
    setEngineSnapshot(engine.snapshot());
    return engine;
  }, [disposeEngine, keyboardPack, keyboardCapture]);

  const runAnimation = useCallback((transport: PracticeTransport, engine: SoundEngine) => {
    const tick = () => {
      const now = performance.now();
      const window = frameWindowRef.current;
      if (window.startedAt === 0) {
        window.startedAt = now;
        window.lastAt = now;
      }
      window.frames += 1;
      window.largestGap = Math.max(window.largestGap, now - window.lastAt);
      window.lastAt = now;
      if (now - window.startedAt >= 500) {
        setFrameHealth({
          fps: Math.round((window.frames * 1000) / (now - window.startedAt)),
          largestGap: Math.round(window.largestGap * 10) / 10,
        });
        frameWindowRef.current = { startedAt: now, lastAt: now, frames: 0, largestGap: 0 };
      }
      const next = transport.snapshot();
      setSnapshot(next);
      setEngineSnapshot(engine.snapshot());
      if (next.state === "completed" || next.state === "stopped") return;
      rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
  }, []);

  const stopLab = useCallback(async () => {
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    rafRef.current = null;

    const transport = transportRef.current;
    transportRef.current = null;
    setSnapshot(EMPTY_SNAPSHOT);

    await Promise.all([
      disposeEngine(),
      transport?.stop(),
    ]);
  }, [disposeEngine]);

  const start = useCallback(async () => {
    cancelRestartRef.current?.();
    const attempt = labAttemptRef.current + 1;
    labAttemptRef.current = attempt;
    setStartupError(null);
    const replacing = selectedEngineId === "physical-keyboard" && engineRef.current?.snapshot().ready;
    const transport = new PracticeTransport({ bpm: 60, totalBeats: 8, countInBeats: 1, clock: "audio" });
    try {
      if (!replacing) await stopLab();
      if (labAttemptRef.current !== attempt) return;
      if (!replacing) transportRef.current = transport;
      const context = await transport.start();
      if (labAttemptRef.current !== attempt) {
        await transport.stop();
        return;
      }
      let engine: SoundEngine;
      if (replacing) {
        // A new device can change the route since selection. Keep the live
        // graph subscribed until the actual replacement reports ready.
        const candidate = createBrowserSoundEngine("physical-keyboard", {
          context, ownsContext: false, keyboardPack, keyboardCapture,
        });
        cancelRestartRef.current = () => {
          cancelRestartRef.current = null;
          void Promise.allSettled([candidate.dispose(), transport.stop()]);
        };
        await candidate.start();
        if (labAttemptRef.current !== attempt) return;
        const status = candidate.snapshot();
        if (!status.ready || status.state !== "running" || transport.context !== context || context.state !== "running") {
          throw new Error(status.lastError ?? "新音频引擎未能启动，请检查音频设备后重试。");
        }
        // Detach the old graph and publish the replacement in the same turn.
        // Closing the previous device can take longer than starting the new one.
        cancelRestartRef.current = null;
        void stopLab().catch(error => {
          if (labAttemptRef.current === attempt && engineRef.current === candidate) {
            setStartupError(`旧音频设备未能完全关闭，${errorMessage(error)}`);
          }
        });
        engine = candidate;
        transportRef.current = transport;
        engineRef.current = engine;
        unsubscribeEngineRef.current = engine.subscribe(setEngineSnapshot);
        setEngineSnapshot(engine.snapshot());
        setUnisonWidth(1);
      } else {
        engine = await activateEngine(selectedEngineId, context);
      }
      if (labAttemptRef.current !== attempt) {
        await engine.dispose();
        return;
      }
      setLogs([]);
      setFrameHealth({ fps: 0, largestGap: 0 });
      frameWindowRef.current = { startedAt: 0, lastAt: 0, frames: 0, largestGap: 0 };
      for (let beat = -1; beat < 8; beat += 1) {
        scheduleMetronome(engine, transport.startTime + beat * beatsToSeconds(1, 60), beat % 3 === 0);
      }
      runAnimation(transport, engine);
    } catch (error) {
      if (labAttemptRef.current !== attempt) return;
      const message = errorMessage(error);
      if (replacing && transportRef.current !== transport) {
        if (cancelRestartRef.current) cancelRestartRef.current();
        else await transport.stop();
      } else await stopLab();
      if (labAttemptRef.current !== attempt) return;
      if (message !== "Sound engine was disposed during startup.") {
        setStartupError(message);
      }
    }
  }, [activateEngine, keyboardCapture, keyboardPack, runAnimation, selectedEngineId, stopLab]);

  const selectEngine = useCallback(async (id: BrowserSoundEngineId) => {
    cancelRestartRef.current?.();
    packCheckRef.current?.abort();
    packCheckRef.current = null;
    setCheckingPack(false);
    const attempt = labAttemptRef.current + 1;
    labAttemptRef.current = attempt;
    setSelectedEngineId(id);
    if (id !== "physical-keyboard") setKeyboardPack(undefined);
    setStartupError(null);
    const transport = transportRef.current;
    const context = transport?.context;
    if (!transport || !context || context.state === "closed") return;
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    try {
      const engine = await activateEngine(id, context);
      if (labAttemptRef.current !== attempt) {
        await engine.dispose();
        return;
      }
      runAnimation(transport, engine);
    } catch (error) {
      if (labAttemptRef.current !== attempt) return;
      const message = errorMessage(error);
      await stopLab();
      if (labAttemptRef.current !== attempt) return;
      if (message !== "Sound engine was disposed during startup.") {
        setStartupError(message);
      }
    }
  }, [activateEngine, runAnimation, stopLab]);

  function playResonance(name: keyof typeof resonance.gestures) {
    const engine = engineRef.current;
    if (!engine?.snapshot().ready) return;
    const clock = engine.clock();
    const start = clock.currentSampleFrame + 2048;
    const at = (seconds: number) => atSampleFrame(start + Math.round(clock.sampleRate * seconds));
    const gesture = resonance.gestures[name];
    const { hold, pedal } = gesture;
    const driver = "driverNote" in gesture ? gesture.driverNote : resonance.driverNote;
    const receiverDown = "receiverVelocity" in gesture
      ? { type: "note-on" as const, velocity: gesture.receiverVelocity }
      : { type: "silent-key-down" as const };
    engine.stopAll(at(0));
    engine.dispatch([
      ...(hold ? [{ ...receiverDown,
        sourceId: "resonance-c5", note: resonance.receiverNote, time: at(resonance.silentDownSeconds) }] : []),
      { type: "note-on", sourceId: "resonance-driver", note: driver, velocity: resonance.velocity, time: at(resonance.strikeSeconds) },
      { type: "note-off", sourceId: "resonance-driver", note: driver, releaseVelocity: resonance.releaseVelocity, time: at(resonance.releaseSeconds) },
      ...("latch" in gesture ? gesture.latch.map(([seconds, position]) => ({ type: "sostenuto" as const, position, time: at(seconds) })) : []),
      ...("shift" in gesture ? gesture.shift.map(([seconds, position]) => ({ type: "una-corda" as const, position, time: at(seconds) })) : []),
      ...pedal.map(([seconds, position]) => ({ type: "sustain" as const, position, time: at(seconds) })),
      ...(hold ? [{ type: "note-off" as const, sourceId: "resonance-c5", note: resonance.receiverNote, releaseVelocity: 0.5, time: at("silentUpSeconds" in gesture ? gesture.silentUpSeconds : resonance.silentUpSeconds) }] : []),
    ]);
  }

  function compareBoard(connected: boolean) {
    const engine = engineRef.current;
    if (!engine?.snapshot().ready) return;
    const clock = engine.clock();
    const start = clock.currentSampleFrame + 2048;
    const at = (seconds: number) => atSampleFrame(start + Math.round(clock.sampleRate * seconds));
    engine.stopAll(at(0));
    engine.dispatch([
      { type: "parameter", parameterId: "board-coupling", value: Number(connected), time: at(0) },
      ...[60, 64, 67].map((note, i) => ({ type: "note-on" as const, sourceId: "board-ab-" + note, note, velocity: 0.78, time: at(0.1 + 0.05*i) })),
      ...[60, 64, 67].map(note => ({ type: "note-off" as const, sourceId: "board-ab-" + note, note, releaseVelocity: 0.5, time: at(1.20) })),
    ]);
  }

  async function playMatchedUnison() {
    const context = transportRef.current?.context;
    if (!context || !engineRef.current?.snapshot().ready) return;
    const gain = comparisonGains[context.sampleRate]?.[unisonWidth];
    if (gain === undefined) return;
    engineRef.current.stopAll();
    changeUnisonWidth(unisonWidth);
    const trial = new PhysicalC4WorkletEngine({ context, mode: "unison", outputGain: gain });
    comparisonRef.current = trial;
    const comparisonClock = () => {
      if (comparisonRef.current !== trial) return;
      const status = trial.snapshot();
      if (status.ready && engineRef.current?.snapshot().ready) return status.clock;
      cancelComparison();
      if (status.lastError) setStartupError(status.lastError);
    };
    try {
      await trial.start();
      const clock = comparisonClock();
      if (!clock) return;
      const start = clock.currentSampleFrame + 1024;
      const at = (seconds: number) => atSampleFrame(start + Math.round(seconds * context.sampleRate));
      trial.dispatch([
        { type: "parameter", parameterId: "unison-width", value: unisonWidth, time: at(0) },
        { type: "note-on", note: comparison.note, velocity: comparison.velocity, sourceId: "matched-a4", time: at(comparison.attackSeconds) },
        { type: "note-off", note: comparison.note, releaseVelocity: 0.5, sourceId: "matched-a4", time: at(comparison.releaseSeconds) },
      ]);
      const finish = () => {
        const current = comparisonClock();
        if (!current) return;
        const remaining = start + comparison.durationSeconds * context.sampleRate - current.currentSampleFrame;
        if (remaining <= 0) { cancelComparison(); return; }
        releaseTimersRef.current.push(window.setTimeout(finish, Math.max(100, remaining / context.sampleRate * 1000)));
      };
      finish();
    } catch (error) {
      if (comparisonRef.current === trial) { cancelComparison(); setStartupError(errorMessage(error)); }
    }
  }

  function changeUnisonWidth(width: number) {
    cancelComparison();
    if (!engineRef.current?.snapshot().ready) return;
    engineRef.current.dispatch({ type: "parameter", parameterId: "unison-width", value: width });
    setUnisonWidth(width);
  }

  const record = useCallback((source: string, eventTimeStamp = performance.now(), notes: number[] = [canChooseKey ? octaveNote : 60], holdMs = 800) => {
    const transport = transportRef.current;
    cancelComparison();
    const engine = engineRef.current;
    if (!transport || !engine || !engine.snapshot().ready) return;
    if (velocitySweep) {
      engine.stopAll();
      setVelocitySweep(null);
    }
    const at = engine.clock().currentTimeSeconds;
    const serial = logSerialRef.current + 1;
    const sources = notes.map((_note, index) => `lab-${source}-${serial}-${index}`);
    engine.dispatch(notes.map((note, index) => ({
      type: "note-on" as const,
      sourceId: sources[index],
      note,
      velocity,
      gain: BROWSER_SOUND_ENGINES.find((candidate) => candidate.id === selectedEngineId)?.labLevel ?? 0.24,
      time: NOW,
    })));
    releaseTimersRef.current.push(window.setTimeout(() => {
      if (engineRef.current !== engine || !engine.snapshot().ready) return;
      engine.dispatch(notes.map((note, index) => ({
        type: "note-off" as const,
        sourceId: sources[index],
        note,
        releaseVelocity: 0.5,
        time: NOW,
      })));
    }, holdMs));
    logSerialRef.current = serial;
    setLogs((current) => [{
      id: serial,
      source,
      beat: transport.beat(),
      performanceTime: performance.now(),
      audioTime: at,
      dispatchDelay: Math.max(0, performance.now() - eventTimeStamp),
    }, ...current].slice(0, 12));
  }, [cancelComparison, canChooseKey, selectedEngineId, octaveNote, velocity, velocitySweep]);

  const playVelocitySweep = useCallback((kind: C4SweepKind) => {
    const engine = engineRef.current;
    if (!engine?.snapshot().ready || (selectedEngineId !== "physical-c4" && !canChooseKey)) return;
    releaseTimersRef.current.forEach((timer) => window.clearTimeout(timer));
    releaseTimersRef.current = [];
    engine.stopAll();
    const sweep = createC4VelocitySweep(engine.clock(), kind, canChooseKey ? octaveNote : 60);
    engine.dispatch(sweep.events);
    setVelocitySweep(sweep);
  }, [canChooseKey, selectedEngineId, octaveNote]);

  const playDamperGesture = (gesture: DamperGesture | ActionGesture) => {
    const engine = engineRef.current;
    if (!engine?.snapshot().ready) return;
    releaseTimersRef.current.forEach((timer) => window.clearTimeout(timer));
    releaseTimersRef.current = [];
    engine.stopAll();
    setVelocitySweep(null);
    const { currentSampleFrame, sampleRate } = engine.clock();
    const start = currentSampleFrame + Math.max(384, Math.round(0.05 * sampleRate));
    const time = (seconds: number) => atSampleFrame(start + Math.round(seconds * sampleRate));
    const sourceId = "lab-key-action";
    const note = isPhysicalKeyboard ? octaveNote : 60;
    const on = (seconds: number) => ({ type: "note-on" as const, note, sourceId, velocity, time: time(seconds) });
    const off = (seconds: number, releaseVelocity = 0.5) => ({ type: "note-off" as const, note, sourceId, releaseVelocity, time: time(seconds) });
    const sustain = (seconds: number, position: number) => ({ type: "sustain" as const, position, time: time(seconds) });
    if (gesture === "slow-repeat" || gesture === "fast-repeat") {
      const interval = gesture === "slow-repeat" ? 0.5 : 0.125;
      engine.dispatch(Array.from({ length: 6 }, (_, i) => [
        on(i * interval), off(i * interval + 0.08),
      ]).flat());
      return;
    }
    if (gesture === "slow-release" || gesture === "fast-release") {
      engine.dispatch([on(0), off(0.4, (gesture === "slow-release" ? 16 : 112) / 127)]);
      return;
    }
    const held = [on(0), off(0.4)];
    if (gesture === "repeat") engine.dispatch([...held, on(0.43), off(0.8), on(0.87), off(1.2)]);
    if (gesture === "release") engine.dispatch(held);
    if (gesture === "half") engine.dispatch([on(0), sustain(0.2, 0.5), off(0.4), sustain(1.6, 0)]);
    if (gesture === "repedal") engine.dispatch([...held, sustain(0.44, 1), sustain(1.6, 0)]);
  };

  const playScale = useCallback(() => {
    const engine = engineRef.current;
    if (!engine || selectedEngineId === "physical-c4") return;
    const { ready, clock, parameters } = engine.snapshot();
    if (!ready) return;
    const start = clock.currentSampleFrame + 3 * (parameters.blockSize || 128);
    const step = Math.round(clock.sampleRate * 0.24);
    const notes = isOctave ? Array.from({ length: 13 }, (_, i) => 60 + i) : [21, 33, 45, 57, 60, 69, 81, 93, 108];
    engine.dispatch(notes.flatMap((note, index) => {
      const sourceId = `scale-${start}-${index}`;
      const frame = start + step * index;
      return [
        { type: "note-on" as const, sourceId, note, velocity: 0.8, time: atSampleFrame(frame) },
        { type: "note-off" as const, sourceId, note, releaseVelocity: 0.5, time: atSampleFrame(frame + Math.round(step * 0.7)) },
      ];
    }));
  }, [isOctave, selectedEngineId]);

  const setPedal = useCallback((type: "sustain" | "sostenuto" | "una-corda", position: number) => {
    const engine = engineRef.current;
    if (!engine?.snapshot().ready) return;
    engine.dispatch({ type, position, time: NOW });
  }, []);

  const togglePause = useCallback(async () => {
    const transport = transportRef.current;
    const engine = engineRef.current;
    if (!transport || !engine?.snapshot().ready) return;
    if (engine.clock().state === "suspended") await engine.resume();
    else await engine.suspend();
    if (transportRef.current !== transport || engineRef.current !== engine) return;
    setSnapshot(transport.snapshot());
    setEngineSnapshot(engine.snapshot());
  }, []);

  useEffect(() => {
    function keydown(event: KeyboardEvent) {
      if (event.repeat || event.code !== "Space") return;
      const target = event.target as HTMLElement | null;
      if (target?.closest("button, a, input, textarea, select")) return;
      event.preventDefault();
      record("keyboard-space", event.timeStamp);
    }
    window.addEventListener("keydown", keydown);
    return () => window.removeEventListener("keydown", keydown);
  }, [record]);

  const stopCurrentLab = useCallback(async () => {
    cancelRestartRef.current?.();
    labAttemptRef.current += 1;
    packCheckRef.current?.abort();
    packCheckRef.current = null;
    setCheckingPack(false);
    await stopLab();
  }, [stopLab]);

  async function selectKeyboardPack(file: File | undefined, capture: KeyboardCapture | undefined) {
    if (cancelRestartRef.current) {
      labAttemptRef.current += 1;
      cancelRestartRef.current();
    }
    packCheckRef.current?.abort();
    packCheckRef.current = null;
    setCheckingPack(false);
    setStartupError(null);
    if (!file) {
      setKeyboardPack(undefined);
      setKeyboardCapture(capture);
      return;
    }
    const check = new AbortController();
    packCheckRef.current = check;
    setCheckingPack(true);
    try {
      const liveContext = transportRef.current?.context;
      const context = liveContext && liveContext.state !== "closed" ? liveContext : new AudioContext();
      const sampleRate = context.sampleRate;
      if (context !== liveContext) void context.close();
      await preflightKeyboardPack(file, sampleRate, capture, check.signal);
      if (packCheckRef.current !== check) return;
      setKeyboardPack(file);
      setKeyboardCapture(capture);
    } catch (error) {
      if (packCheckRef.current === check) setStartupError(errorMessage(error));
    } finally {
      if (packCheckRef.current === check) {
        packCheckRef.current = null;
        setCheckingPack(false);
      }
    }
  }

  useEffect(() => () => {
    cancelRestartRef.current?.();
    packCheckRef.current?.abort();
    packCheckRef.current = null;
    labAttemptRef.current += 1;
    void stopLab();
  }, [stopLab]);

  const engineClock = engineSnapshot?.clock;
  const sweepFrame = engineClock?.currentSampleFrame ?? 0;
  const sweepIndex = velocitySweep
    ? Math.max(0, Math.min(velocitySweep.velocities.length - 1,
      Math.floor((sweepFrame - velocitySweep.startFrame) / velocitySweep.stepFrames)))
    : 0;
  const sweepRunning = velocitySweep !== null && sweepFrame < velocitySweep.endFrame;
  const hammer = engineSnapshot?.parameters;

  const liveCapture = engineSnapshot?.ready ? engineSnapshot.capture : undefined;
  return (
    <main className="engine-lab">
      <header>
        <Link href="/"><ArrowLeft size={20} />返回产品</Link>
        <div><Pulse size={24} weight="fill" /><h1>练习引擎诊断台</h1></div>
        <span>仅开发使用</span>
      </header>

      <section className="lab-grid">
        <article className="lab-card lab-clock">
          <h2>声音引擎</h2>
          <label>
            当前实现
            <select
              value={selectedEngineId}
              onChange={(event: React.ChangeEvent<HTMLSelectElement>) => void selectEngine(event.target.value as BrowserSoundEngineId)}
            >
              {BROWSER_SOUND_ENGINES.map((engine) => (
                <option value={engine.id} key={engine.id}>{engine.label}</option>
              ))}
            </select>
          </label>
          <p>{BROWSER_SOUND_ENGINES.find((engine) => engine.id === selectedEngineId)?.description}</p>
          {isPhysicalKeyboard && <>
            <label>下次启动的拾音机位
              <select value={keyboardCapture ?? ""} disabled={checkingPack} onChange={event =>
                void selectKeyboardPack(keyboardPack, (event.target.value || undefined) as KeyboardCapture | undefined)}>
                <option value="">开发模型原始混音</option>
                {([["performer", "演奏者"], ["inside", "琴内"], ["audience", "听众席"]] as const).map(([id, label]) => (
                  <optgroup key={id} label={label}>
                    <option value={id + "/spaced-omni"}>{label} · 间隔全指向</option>
                    <option value={id + "/xy-cardioid"}>{label} · XY 心形</option>
                  </optgroup>
                ))}
              </select>
            </label>
            {liveCapture && <fieldset>
              <legend>演奏中移动麦克风</legend>
              {([["左右位置", -1.5, 1.5], ["前后位置", -1.5, 3], ["离琴面高度", 0.05, 2], ["指向琴面的位置", -1, 1]] as const)
                .slice(0, liveCapture.directional ? 4 : 3).map(([label, min, max], axis) => (
                  <label key={label}>{label}
                    <input type="range" min={min} max={max} step={0.01} defaultValue={liveCapture.coordinates[axis]}
                      onChange={event => engineRef.current?.moveMicrophone?.(axis, Number(event.target.value))} />
                    <output>{liveCapture.coordinates[axis].toFixed(2)} m</output>
                  </label>
                ))}
            </fieldset>}
            <label>全键盘模型文件（可选）
              <input type="file" accept=".mlpiano" onChange={(event) => {
                const file = event.currentTarget.files?.[0];
                event.currentTarget.value = "";
                if (file) void selectKeyboardPack(file, keyboardCapture);
              }} />
            </label>
            <p role="status">{checkingPack ? "正在校验模型文件…" : `下次启动模型：${keyboardPack?.name ?? "内置模型"}`}</p>
            <p>{keyboardSwitchStatus(engineSnapshot?.keyboardSwitchBlockers)}更换模型仍需重新启动。</p>
            {(keyboardPack || checkingPack) && <button type="button" onClick={() => void selectKeyboardPack(undefined, keyboardCapture)}>恢复内置模型</button>}
          </>}
          <dl>
            <div><dt>状态</dt><dd>{engineSnapshot?.state ?? "未启动"}</dd></div>
            <div><dt>就绪</dt><dd>{engineSnapshot?.ready ? "是" : "否"}</dd></div>
            {engineSnapshot?.capture && <>
              <div><dt>拾音传播延迟</dt><dd>{engineSnapshot.capture.delayFrames} 帧</dd></div>
              <div><dt>拾音滤波器存储</dt><dd>{engineSnapshot.capture.storageBytes} B</dd></div>
              <div><dt>左右声道相关系数</dt><dd>{engineSnapshot.capture.correlation?.toFixed(3) ?? "—"}</dd></div>
              <div><dt>单声道折叠</dt><dd>{engineSnapshot.capture.monoFoldDb == null ? "—" : engineSnapshot.capture.monoFoldDb.toFixed(2) + " dB"}</dd></div>
            </>}
            <div><dt>活动 voice</dt><dd>{engineSnapshot?.activeVoices ?? 0}</dd></div>
            <div><dt>最后事件</dt><dd>{engineSnapshot?.lastEventType ?? "—"}</dd></div>
            <div><dt>最后错误</dt><dd>{engineSnapshot?.lastError ?? startupError ?? "—"}</dd></div>
            <div><dt>路由版本</dt><dd>{engineSnapshot?.routeVersion ?? 0}</dd></div>
            <div><dt>render block</dt><dd>{engineSnapshot?.parameters.blockSize ?? "—"} frames</dd></div>
            <div><dt>deadline ratio</dt><dd>{typeof engineSnapshot?.parameters.renderDeadlineRatio === "number" ? engineSnapshot.parameters.renderDeadlineRatio.toFixed(3) : "—"}</dd></div>
            <div><dt>WASM memory</dt><dd>{typeof engineSnapshot?.parameters.wasmMemoryBytes === "number" ? Math.round(engineSnapshot.parameters.wasmMemoryBytes / 1024) : "—"} KiB</dd></div>
            <div><dt>underruns</dt><dd>{engineSnapshot?.parameters.underruns ?? "—"}</dd></div>
            <div><dt>late events</dt><dd>{engineSnapshot?.parameters.lateEvents ?? "—"}</dd></div>
            <div><dt>queue overflow</dt><dd>{engineSnapshot?.parameters.overflowEvents ?? "—"}</dd></div>
          </dl>
          <div className="dialog-actions">
            <button type="button" disabled={checkingPack} onClick={() => void start()}><Play size={18} weight="fill" />启动</button>
            <button type="button" onClick={() => void togglePause()}><Pause size={18} weight="fill" />暂停/继续</button>
            <button type="button" onClick={() => void stopCurrentLab()}><Stop size={18} weight="fill" />停止</button>
          </div>
          <button type="button" className="lab-link" onClick={() => void engineRef.current?.handleRouteChange()}>模拟输出路由变化</button>
        </article>

        <article className="lab-card lab-clock">
          <h2>统一时钟</h2>
          <dl>
            <div><dt>Transport</dt><dd>{snapshot.state}</dd></div>
            <div><dt>当前拍</dt><dd>{snapshot.beat.toFixed(3)}</dd></div>
            <div><dt>AudioContext</dt><dd>{(engineClock?.currentTimeSeconds ?? 0).toFixed(3)} s</dd></div>
            <div><dt>sample frame</dt><dd>{engineClock?.currentSampleFrame ?? 0}</dd></div>
            <div><dt>采样率</dt><dd>{engineClock?.sampleRate ?? 0} Hz</dd></div>
            <div><dt>base latency</dt><dd>{engineClock?.baseLatencySeconds?.toFixed(4) ?? "—"} s</dd></div>
            <div><dt>output latency</dt><dd>{engineClock?.outputLatencySeconds?.toFixed(4) ?? "—"} s</dd></div>
            <div><dt>画面帧率</dt><dd>{frameHealth.fps || "—"} FPS</dd></div>
            <div><dt>最大帧间隔</dt><dd>{frameHealth.largestGap || "—"} ms</dd></div>
          </dl>
        </article>

        <article className="lab-card lab-input">
          <h2>输入事件</h2>
          <label>
            触键力度 {velocity.toFixed(3)} · MIDI {Math.round(velocity * 127)}
            <input aria-label="触键力度" type="range" min="0.001" max="1" step="0.001" value={velocity}
              onChange={(event: React.ChangeEvent<HTMLInputElement>) => setVelocity(Number(event.target.value))} />
          </label>
          <button type="button" className="lab-tap" disabled={!engineSnapshot?.ready} onPointerDown={(event: React.PointerEvent<HTMLButtonElement>) => record("pointer-c4", event.timeStamp)}>{canChooseKey ? "当前音 · 点击或空格" : "C4 · 点击或空格"}</button>
          <div className="dialog-actions">
          <button type="button" disabled={selectedEngineId === "physical-c4"} onClick={(event: React.MouseEvent<HTMLButtonElement>) => record("c-major", event.timeStamp, [60, 64, 67])}>C 大三和弦</button>
            <button type="button" disabled={selectedEngineId === "physical-c4"} onClick={(event: React.MouseEvent<HTMLButtonElement>) => record("wide-chord", event.timeStamp, isOctave ? [60, 67, 72] : [48, 60, 67, 72])}>宽音域和弦</button>
            <button type="button" disabled={selectedEngineId === "physical-c4" || !engineSnapshot?.ready} onClick={playScale}>{isOctave ? "C4–C5 半音阶" : "A0–C8 音阶"}</button>
          </div>
          {canChooseKey && (
            <>
              <label>试奏琴键
                <select value={octaveNote} onChange={(event) => setChosenNote(Number(event.target.value))}>
                  {Array.from({length: isOctave ? 13 : 88}, (_, i) => {
                    const midi = (isOctave ? 60 : 21) + i;
                    const name = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"][midi % 12];
                    return <option key={midi} value={midi}>{name}{Math.floor(midi / 12) - 1}</option>;
                  })}
                </select>
              </label>
              <div className="dialog-actions">
                <button type="button" disabled={!engineSnapshot?.ready} onClick={() => record("interval", performance.now(), [60, 67])}>纯五度</button>
                <button type="button" disabled={!engineSnapshot?.ready} onClick={() => record("long-decay", performance.now(), [octaveNote], 10000)}>长音 10 秒</button>
                <button type="button" disabled={!engineSnapshot?.ready || sweepRunning} onClick={() => playVelocitySweep("listening")}>当前音 ppp–fff</button>
              </div>
            </>
          )}
          {isPhysicalKeyboard && (
            <fieldset disabled={!engineSnapshot?.ready}>
              <legend>当前琴键的复奏与松键</legend>
              <div className="dialog-actions">
                <button type="button" onClick={() => playDamperGesture("slow-repeat")}>慢复奏 · 2 Hz</button>
                <button type="button" onClick={() => playDamperGesture("fast-repeat")}>快复奏 · 8 Hz</button>
                <button type="button" onClick={() => playDamperGesture("slow-release")}>慢松键 · 16</button>
                <button type="button" onClick={() => playDamperGesture("fast-release")}>快松键 · 112</button>
              </div>
            </fieldset>
          )}
          {selectedEngineId === "physical-unison" && (
            <fieldset disabled={!engineSnapshot?.ready}>
              <legend>同音弦宽度</legend>
              <label>调谐倍率 {unisonWidth.toFixed(2)}
                <input type="range" min="0" max="2" step="0.01" value={unisonWidth}
                  onChange={(event) => changeUnisonWidth(Number(event.target.value))} />
              </label>
              <div className="lab-actions">
                {([["零", 0], ["窄", 0.5], ["标准", 1], ["宽", 2]] as const).map(([label, width]) => (
                  <button type="button" key={width} aria-pressed={unisonWidth === width} onClick={() => changeUnisonWidth(width)}>{label}</button>
                ))}
                <button type="button"
                  disabled={comparisonGains[engineSnapshot?.clock.sampleRate ?? 0]?.[unisonWidth] === undefined}
                  onClick={() => void playMatchedUnison()}>等响度试听 A4（9 秒）</button>
              </div>
            </fieldset>
          )}
          <ol>
            {logs.length === 0 ? <li className="empty">启动时钟后记录事件</li> : logs.map((entry) => (
              <li key={entry.id}><b>{entry.source}</b><span>beat {entry.beat.toFixed(3)}</span><small>分发 {entry.dispatchDelay.toFixed(1)} ms</small></li>
            ))}
          </ol>
        </article>

        {(selectedEngineId === "physical-board" || isPhysicalKeyboard) && (
          <article className="lab-card lab-clock">
            <h2>共享音板</h2>
            <div className="dialog-actions">
              <button type="button" disabled={!engineSnapshot?.ready} onClick={() => compareBoard(true)}>同一和弦 · 接通琴桥</button>
              <button type="button" disabled={!engineSnapshot?.ready} onClick={() => compareBoard(false)}>同一和弦 · 断开琴桥</button>
            </div>
            <dl>
              <div><dt>音板储能</dt><dd>{(engineSnapshot?.board?.energy ?? 0).toExponential(3)} J</dd></div>
              <div><dt>振动模态</dt><dd>{engineSnapshot?.board?.active ?? 0} / {engineSnapshot?.board?.modes.length ?? 0}</dd></div>
              <div><dt>整琴能量收支误差</dt><dd>{(engineSnapshot?.board?.balance ?? 0).toExponential(2)} J</dd></div>
            </dl>
            <h3>击 C4，观察未击打的 C5</h3>
            <div className="dialog-actions">
              <button type="button" disabled={!engineSnapshot?.ready} onClick={() => playResonance("damped")}>C5 制音对照</button>
              <button type="button" disabled={!engineSnapshot?.ready} onClick={() => playResonance("silentHold")}>静默按住 C5</button>
              <button type="button" disabled={!engineSnapshot?.ready} onClick={() => playResonance("sostenuto")}>中踏板捕获 C5</button>
              <button type="button" disabled={!engineSnapshot?.ready} onClick={() => playResonance("half")}>半踏板共鸣</button>
              <button type="button" disabled={!engineSnapshot?.ready} onClick={() => playResonance("capture")}>松键前踩踏板</button>
              <button type="button" disabled={!engineSnapshot?.ready} onClick={() => playResonance("repedal")}>复踏共鸣</button>
              <button type="button" disabled={!engineSnapshot?.ready} onClick={() => playResonance("flutter")}>颤踏共鸣</button>
            </div>
            <dl>
              <div><dt>C5 琴弦储能</dt><dd>{(engineSnapshot?.board?.receiverEnergy ?? 0).toExponential(3)} J</dd></div>
              <div><dt>C5 琴槌输入</dt><dd>{(engineSnapshot?.board?.receiverHammerInput ?? 0).toExponential(3)} J</dd></div>
              <div><dt>C5 制音器抬升</dt><dd>{Math.round(100 * (engineSnapshot?.board?.receiverLift ?? 0))}%</dd></div>
              <div><dt>琴槌横移位置</dt><dd>{Math.round(100 * (engineSnapshot?.pedals.unaCorda ?? 0))}%</dd></div>
              <div><dt>共鸣观测帧</dt><dd>{engineSnapshot?.board?.frame ?? 0}</dd></div>
            </dl>
            <p>各模态占当前音板储能的比例</p>
            <ol>
              {engineSnapshot?.board?.modes.map((energy, i) => (
                <li key={i}><label>模态 {i + 1} <meter min={0} max={1}
                  value={energy / (engineSnapshot.board?.energy || 1)} /></label></li>
              ))}
            </ol>
          </article>
        )}

        {selectedEngineId === "physical-c4" && (
          <article className="lab-card lab-clock">
            <h2>C4 琴槌与力度</h2>
            <p>听轻弹到重弹的起音与泛音变化。连续扫描保留琴弦余振；逐档独立测量见离线报告。</p>
            <div className="dialog-actions">
              <button type="button" disabled={!engineSnapshot?.ready || sweepRunning} onClick={() => playVelocitySweep("listening")}>ppp–fff 试听</button>
              <button type="button" disabled={!engineSnapshot?.ready || sweepRunning} onClick={() => playVelocitySweep("full")}>扫描 127 档力度</button>
              <button type="button" disabled={!engineSnapshot?.ready} onClick={() => {
                engineRef.current?.stopAll();
                setVelocitySweep(null);
              }}>停止试听</button>
            </div>
            <p aria-live="polite">{sweepRunning && velocitySweep
              ? `扫描 ${sweepIndex + 1}/${velocitySweep.velocities.length} · 力度 ${velocitySweep.velocities[sweepIndex].toFixed(3)}`
              : velocitySweep ? "扫描完成" : "127 档扫描约 32 秒；7 档试听约 11 秒。"}</p>
            <div className="dialog-actions">
              {([["release", "松键"], ["repeat", "同力度复奏"], ["half", "半踏板"], ["repedal", "复踏捕获"]] as const).map(([gesture, label]) => (
                <button key={gesture} type="button" disabled={!engineSnapshot?.ready} onClick={() => playDamperGesture(gesture)}>{label}</button>
              ))}
            </div>
            <dl>
              <div><dt>诊断采样帧</dt><dd>{hammer?.diagnosticEndFrame ?? 0}</dd></div>
              <div><dt>制音器抬升</dt><dd>{Math.round(100 * (hammer?.damperLift ?? 0))}%</dd></div>
              <div><dt>琴槌初速度</dt><dd>{(hammer?.hammerInitialVelocityMps ?? 0).toFixed(3)} m/s</dd></div>
              <div><dt>接触峰值力</dt><dd>{(hammer?.hammerPeakForceNewtons ?? 0).toFixed(3)} N</dd></div>
              <div><dt>最大毡压缩</dt><dd>{(hammer?.hammerPeakCompressionMm ?? 0).toFixed(4)} mm</dd></div>
              <div><dt>接触时长</dt><dd>{(hammer?.hammerContactMs ?? 0).toFixed(3)} ms</dd></div>
              <div><dt>琴弦能量</dt><dd>{(hammer?.hammerStringEnergyJoules ?? 0).toExponential(3)} J</dd></div>
              <div><dt>累计输入能量</dt><dd>{(hammer?.hammerInputEnergyJoules ?? 0).toExponential(3)} J</dd></div>
              <div><dt>累计耗散能量</dt><dd>{(hammer?.hammerDissipatedEnergyJoules ?? 0).toExponential(3)} J</dd></div>
              <div><dt>最大能量余额误差</dt><dd>{(hammer?.hammerMaxEnergyErrorJoules ?? 0).toExponential(3)} J</dd></div>
            </dl>
            <p>峰值和时长保留最近一次击弦结果；诊断由音频块更新。当前参数尚未用真实钢琴数据校准。</p>
          </article>
        )}

        <article className="lab-card lab-input">
          <h2>踏板事件</h2>
          {(selectedEngineId === "physical-board" || isPhysicalKeyboard) && (
            <button type="button" disabled={!engineSnapshot?.ready} onClick={() => playResonance("threePedals")}>
              三踏板交叠 · 捕获 C5 后击 G4
            </button>
          )}
          <label>
            Sustain {Math.round(pedals.sustain * 100)}%
            <input type="range" min="0" max="1" step={selectedEngineId === "basic-piano" ? "1" : "0.01"} disabled={!engineSnapshot?.ready} value={pedals.sustain} onChange={(event: React.ChangeEvent<HTMLInputElement>) => setPedal("sustain", Number(event.target.value))} />
          </label>
          <label>
            Sostenuto {Math.round(pedals.sostenuto * 100)}%
            <input type="range" min="0" max="1" step="0.01" disabled={!engineSnapshot?.ready || selectedEngineId === "basic-piano"} value={pedals.sostenuto} onChange={(event: React.ChangeEvent<HTMLInputElement>) => setPedal("sostenuto", Number(event.target.value))} />
          </label>
          <label>
            Una corda {Math.round(pedals.unaCorda * 100)}%
            <input type="range" min="0" max="1" step="0.01" disabled={!engineSnapshot?.ready || !supportsUnaCorda} value={pedals.unaCorda} onChange={(event: React.ChangeEvent<HTMLInputElement>) => setPedal("una-corda", Number(event.target.value))} />
          </label>
          <div className="dialog-actions">
            <button type="button" disabled={!engineSnapshot?.ready} onClick={() => setPedal("sustain", pedals.sustain >= 0.5 ? 0 : 1)}>切换延音</button>
            <button type="button" disabled={!engineSnapshot?.ready} onClick={() => {
              setPedal("sustain", 0);
              if (selectedEngineId !== "basic-piano") setPedal("sostenuto", 0);
              if (supportsUnaCorda) {
                setPedal("una-corda", 0);
              }
            }}>释放全部</button>
          </div>
        </article>

        <article className="lab-card lab-content">
          <h2>内容包</h2>
          <dl>
            <div><dt>曲目</dt><dd>{mariageAmourContent.title}</dd></div>
            <div><dt>校准事件</dt><dd>{mariageAmourContent.events.length}</dd></div>
            <div><dt>可运行练习</dt><dd>{mariageAmourContent.exercises.length}</dd></div>
            <div><dt>拍号</dt><dd>{mariageAmourContent.beatsPerMeasure}/4</dd></div>
            <div><dt>参考速度</dt><dd>{mariageAmourContent.referenceBpm} BPM</dd></div>
          </dl>
          <Link className="lab-link" href="/practice/B1-02">打开节奏关卡</Link>
        </article>
      </section>
    </main>
  );
}

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : String(error);
}
