import { LegacyWebAudioEngine, type LegacyWebAudioProfile } from "./legacy-web-audio-engine.ts";
import { PhysicalC4WorkletEngine, WORKLET_MODELS } from "./physical-c4-worklet-engine.ts";
import type { KeyboardCapture, SoundEngine } from "./sound-engine.ts";

export const BROWSER_SOUND_ENGINES = [
  {
    id: WORKLET_MODELS.basic.id,
    label: WORKLET_MODELS.basic.label,
    mode: "basic",
    description: "分析式参数的 88 键、最多 32 个同时发声的按键；音质和踏板仍在开发。",
    kind: "physical" as const,
    profile: "basic-piano",
    labLevel: 1.0,
  },
  {
    id: WORKLET_MODELS.c4.id,
    label: WORKLET_MODELS.c4.label,
    mode: "c4",
    description: "非线性琴槌驱动 C4 琴弦，可试奏松键、半踏板、复踏和同音复奏。参数待实琴校准。",
    kind: "physical" as const,
    profile: "physical-c4",
    labLevel: 1.0,
  },
  {
    id: WORKLET_MODELS.octave.id,
    label: WORKLET_MODELS.octave.label,
    mode: "octave",
    description: "C4 至 C5 的 13 个键各有独立的刚性弦、琴槌和制音器。",
    kind: "physical" as const,
    profile: "physical-octave",
    labLevel: 1.0,
  },
  {
    id: WORKLET_MODELS.unison.id,
    label: WORKLET_MODELS.unison.label,
    mode: "unison",
    description: "一个琴槌击打同键的多根琴弦。C4 为单弦，升 C4 至 E4 为双弦，F4 至 C5 为三弦。",
    kind: "physical" as const,
    profile: "physical-unison",
    labLevel: 1.0,
  },
  {
    id: WORKLET_MODELS.board.id,
    label: WORKLET_MODELS.board.label,
    mode: "board",
    description: "13 个键从不同琴桥位置连接同一块音板，可听到双向耦合和两处拾音的差异。",
    kind: "physical" as const,
    profile: "physical-board",
    labLevel: 1.0,
  },
  {
    id: WORKLET_MODELS.keyboard.id,
    label: WORKLET_MODELS.keyboard.label,
    mode: "keyboard",
    description: "A0 至 C8 的 88 键共用物理音板，支持同音弦、连续踏板和交感共鸣。实时性能仍在验证。",
    kind: "physical" as const,
    profile: "physical-keyboard",
    labLevel: 1.0,
  },
  {
    id: "legacy-lesson-tone",
    label: "当前课程音色",
    description: "课程示范的三角波与二次泛音基线，用于响度匹配 A/B。",
    kind: "legacy" as const,
    profile: "lesson-tone" as LegacyWebAudioProfile,
    labLevel: 0.24,
  },
  {
    id: "legacy-interactive-piano",
    label: "当前交互钢琴",
    description: "首页三泛音、滤波与压缩基线，用于响度匹配 A/B。",
    kind: "legacy" as const,
    profile: "interactive-piano" as LegacyWebAudioProfile,
    labLevel: 0.24,
  },
] as const;

export type BrowserSoundEngineId = (typeof BROWSER_SOUND_ENGINES)[number]["id"];

export type BrowserSoundEngineOptions = {
  context?: AudioContext;
  ownsContext?: boolean;
  keyboardPack?: Blob;
  keyboardCapture?: KeyboardCapture;
};

const lessonEngineByContext = new WeakMap<AudioContext, SoundEngine>();

export function getBrowserSoundEngineDescriptor(id: BrowserSoundEngineId) {
  const descriptor = BROWSER_SOUND_ENGINES.find((candidate) => candidate.id === id);
  if (!descriptor) throw new Error(`Unknown browser sound engine: ${id}`);
  return descriptor;
}

export function createBrowserSoundEngine(
  id: BrowserSoundEngineId,
  options: BrowserSoundEngineOptions = {},
): SoundEngine {
  const descriptor = getBrowserSoundEngineDescriptor(id);
  if (descriptor.kind === "physical") {
    return new PhysicalC4WorkletEngine({ ...options, mode: descriptor.mode });
  }
  return new LegacyWebAudioEngine({
    id: descriptor.id,
    label: descriptor.label,
    profile: descriptor.profile,
    context: options.context,
    ownsContext: options.ownsContext,
  });
}

export function getLegacyLessonEngineForContext(context: AudioContext) {
  const existing = lessonEngineByContext.get(context);
  if (existing) return existing;
  const engine = createBrowserSoundEngine("legacy-lesson-tone", {
    context,
    ownsContext: false,
  });
  lessonEngineByContext.set(context, engine);
  return engine;
}
