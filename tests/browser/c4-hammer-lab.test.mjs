import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { createServer } from "node:net";
import path from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import test from "node:test";
import { chromium } from "playwright";

const root = path.resolve(import.meta.dirname, "../..");

async function keyboardPackage() {
  const fixture = path.join(root, "fixtures/physical-keyboard");
  const payload = (await readFile(path.join(fixture, "full-keyboard.mlpiano"), "utf8")).replaceAll("\r\n", "\n");
  const provenance = await readFile(path.join(fixture, "elastic-calibration.json"));
  const magic = "MOONLIGHT_PHYSICAL_KEYBOARD_V2\n";
  return ({ abi = 8, keys = 88 } = {}) => {
    const body = [
      "schema=2", "native_abi=1", `wasm_abi=${abi}`,
      "voicing_id=development", "capture_id=dry-line", "generator=browser-test-v1", "source_license=test-fixture",
      `provenance_sha256=${createHash("sha256").update(provenance).digest("hex")}`,
      "asset=keyboard-parameters-v1", "range_profile=physical-keyboard-v1", "limits=24,3,512",
      payload.match(/^instrument_id=.+$/m)[0], `key_count=${keys}`,
      `string_count=${payload.match(/^course=/gm).length}`, `board_modes=${payload.match(/^board_mode=/gm).length}`,
      `payload_bytes=${Buffer.byteLength(payload)}`, "", payload,
    ].join("\n");
    const digest = createHash("sha256").update(magic).update(body).digest("hex");
    return Buffer.from(`${magic}sha256=${digest}\n${body}`);
  };
}

async function openLab(t, engineId, capture, beforeStart) {
  let origin = process.env.PIANO_LAB_URL;
  let server;
  if (!origin) {
    const reservation = createServer();
    await new Promise(resolve => reservation.listen(0, "127.0.0.1", resolve));
    const port = reservation.address().port;
    await new Promise(resolve => reservation.close(resolve));
    origin = `http://127.0.0.1:${port}`;
    server = spawn(process.execPath, ["node_modules/vinext/dist/cli.js", "start", "--port", String(port)], {
      cwd: root,
      env: { ...process.env, WRANGLER_LOG_PATH: "work/lab-test-wrangler.log" },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let output = "";
    server.stdout.on("data", chunk => { output = (output + chunk).slice(-4000); });
    server.stderr.on("data", chunk => { output = (output + chunk).slice(-4000); });
    t.after(() => { server.kill("SIGTERM"); });
    const deadline = Date.now() + 20000;
    for (;;) {
      if (server.exitCode !== null) throw new Error(`Production lab exited: ${output}`);
      try { if ((await fetch(`${origin}/lab/engine`)).ok) break; } catch { /* Server is starting. */ }
      if (Date.now() >= deadline) throw new Error(`Build the production app before this test: ${output}`);
      await delay(100);
    }
  }

  const browser = await chromium.launch({ headless: true, executablePath: process.env.PIANO_CHROMIUM_PATH || undefined });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const pageErrors = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  await page.goto(`${origin}/lab/engine`, { waitUntil: "networkidle" });
  await page.getByRole("combobox").selectOption(engineId);
  if (capture) await page.getByLabel("下次启动的拾音机位").selectOption(capture);
  if (beforeStart) await page.evaluate(beforeStart);
  await page.getByRole("button", { name: "启动", exact: true }).click();
  const value = label => page.getByText(label, { exact: true }).locator("..").locator("dd");
  const waitValue = (label, expected) => page.waitForFunction(({ label, expected }) => {
    const field = Array.from(document.querySelectorAll("dt")).find(node => node.textContent === label);
    return field?.nextElementSibling?.textContent === expected;
  }, { label, expected });
  await waitValue("就绪", "是");
  return { page, pageErrors, value, waitValue };
}

function observeKeyboard(t) {
  return openLab(t, "physical-keyboard", undefined, () => {
    window.AudioWorkletNode = new Proxy(AudioWorkletNode, {
      construct(target, args) {
        const node = Reflect.construct(target, args);
        if (args[2]?.processorOptions?.mode === "keyboard") window.labKeyboard = node;
        return node;
      },
    });
  });
}

test("shared device changes reach the keyboard after the transport animation ends", { timeout: 60000 }, async t => {
  const { page, pageErrors, waitValue } = await observeKeyboard(t);
  await waitValue("Transport", "completed");
  const pausedAt = await page.evaluate(async () => {
    const context = window.labKeyboard.context;
    await context.suspend();
    return context.currentTime;
  });
  await waitValue("状态", "suspended");
  await waitValue("就绪", "是");
  await page.evaluate(() => window.labKeyboard.context.resume());
  await page.waitForFunction(time => window.labKeyboard.context.currentTime > time, pausedAt, { timeout: 5000 });
  await waitValue("状态", "running");
  await waitValue("就绪", "是");
  await page.evaluate(() => window.labKeyboard.context.close());
  await waitValue("状态", "closed");
  await waitValue("就绪", "否");
  await page.getByRole("button", { name: "启动", exact: true }).click();
  await waitValue("就绪", "是");
  await waitValue("状态", "running");
  await waitValue("最后错误", "—");
  await page.waitForFunction(() => window.labKeyboard.context.state === "running" &&
    window.labKeyboard.context.currentTime > 0, null, { timeout: 5000 });
  assert.deepEqual(pageErrors, []);
});

test("transport follows the device through rejected pause and resume attempts and retries", { timeout: 60000 }, async t => {
  const { page, pageErrors, value, waitValue } = await observeKeyboard(t);
  await waitValue("Transport", "playing");
  await page.evaluate(() => {
    const context = window.labKeyboard.context;
    for (const action of ["suspend", "resume"]) {
      context[action] = async () => {
        delete context[action];
        throw new Error(`Rejected ${action}`);
      };
    }
    window.playbackClock = () => {
      const beat = [...document.querySelectorAll("dt")].find(node => node.textContent === "当前拍");
      return { device: context.state, time: context.currentTime, beat: Number(beat.nextElementSibling.textContent) };
    };
  });
  const toggle = async (state, error = "—") => {
    await page.getByRole("button", { name: "暂停/继续" }).click();
    await waitValue("状态", state);
    await waitValue("最后错误", error);
    await waitValue("就绪", "是");
  };
  const moving = async () => {
    const before = await page.evaluate(() => window.playbackClock());
    assert.equal(before.device, "running");
    await page.waitForFunction(previous => {
      const now = window.playbackClock();
      return now.time > previous.time && now.beat > previous.beat;
    }, before, { timeout: 3000 });
    assert.equal(await value("Transport").innerText(), "playing");
  };
  await toggle("error", "Rejected suspend");
  await moving();
  await toggle("suspended");
  await waitValue("Transport", "paused");
  const frozen = await page.evaluate(() => window.playbackClock());
  assert.equal(frozen.device, "suspended");
  await delay(200);
  assert.deepEqual(await page.evaluate(() => window.playbackClock()), frozen);
  await toggle("error", "Rejected resume");
  await delay(200);
  assert.equal(await value("Transport").innerText(), "paused");
  assert.deepEqual(await page.evaluate(() => window.playbackClock()), frozen);
  await toggle("running");
  await moving();
  assert.deepEqual(pageErrors, []);
});

test("a pending key release cannot revive a failed keyboard processor", { timeout: 60000 }, async t => {
  const { page, pageErrors, value, waitValue } = await observeKeyboard(t);
  await page.evaluate(() => {
    const node = window.labKeyboard;
    const post = node.port.postMessage.bind(node.port);
    window.tapEvents = [];
    node.port.postMessage = (message, ...rest) => {
      post(message, ...rest);
      if (!message?.sourceId?.startsWith("lab-pointer-c4-")) return;
      window.tapEvents.push(message.kind);
      if (message.kind === 1) queueMicrotask(() => {
        // The pointer handler has armed its 800 ms release. Wait past it on the same timer queue.
        node.dispatchEvent(new Event("processorerror"));
        setTimeout(() => { window.pastRelease = true; }, 900);
      });
    };
  });
  const tap = page.getByRole("button", { name: "当前音 · 点击或空格" });
  await tap.click();
  await waitValue("状态", "error");
  await waitValue("就绪", "否");
  await page.waitForFunction(() => window.pastRelease, null, { polling: 25, timeout: 5000 });
  assert.deepEqual(await page.evaluate(() => window.tapEvents), [1]);
  assert.equal(await value("状态").innerText(), "error");
  assert.equal(await value("就绪").innerText(), "否");
  assert.equal(await value("最后错误").innerText(), "AudioWorklet processor failed.");
  assert.equal(await tap.isDisabled(), true);
  assert.deepEqual(pageErrors, []);
});

async function monitorKeyboardLoads(page) {
  await page.evaluate(() => {
    const disconnect = AudioWorkletNode.prototype.disconnect;
    window.packDisconnects = 0;
    window.acceptedReads = 0;
    window.packChecks = 0;
    const read = File.prototype.arrayBuffer;
    File.prototype.arrayBuffer = function (...args) {
      if (this.name === "accepted.mlpiano") window.acceptedReads++;
      return read.apply(this, args);
    };
    const post = Worker.prototype.postMessage;
    Worker.prototype.postMessage = function (message, ...args) {
      if (message?.route && message?.bytes) {
        window.packChecks++;
        window.checkModule = message.wasmModule;
        window.checkRoute = message.route;
      }
      return post.call(this, message, ...args);
    };
    AudioWorkletNode.prototype.disconnect = function (...args) {
      window.packDisconnects++;
      return disconnect.apply(this, args);
    };
    window.AudioWorkletNode = new Proxy(AudioWorkletNode, {
      construct(target, args) {
        const options = args[2]?.processorOptions;
        const node = Reflect.construct(target, args);
        if (options?.mode === "keyboard") {
          window.startedPack = new TextDecoder().decode(options.keyboardPack);
          window.reusedModule = options.wasmModule instanceof WebAssembly.Module && options.wasmModule === window.approvedModule;
          window.startedRoute = options.keyboardRoute;
        }
        return node;
      },
    });
  });
}

test("the lab retains a validated V2 keyboard across checksum, ABI and topology failures", { timeout: 60000 }, async t => {
  const { page, pageErrors, waitValue } = await openLab(t, "physical-keyboard");
  const makePack = await keyboardPackage();
  const accepted = makePack();
  const corrupt = Buffer.from(accepted);
  corrupt[corrupt.length - 2] ^= 1;
  const input = page.getByLabel("全键盘模型文件（可选）");
  const select = (name, buffer) => input.setInputFiles({ name, mimeType: "application/octet-stream", buffer });
  const selected = page.getByText("下次启动模型：accepted.mlpiano", { exact: true });
  await monitorKeyboardLoads(page);
  await select("accepted.mlpiano", accepted);
  await selected.waitFor();
  await page.getByRole("button", { name: "当前音 · 点击或空格" }).click();
  await page.waitForFunction(() => Array.from(document.querySelectorAll("dt")).some(node =>
    node.textContent === "活动 voice" && Number(node.nextElementSibling?.textContent) > 0));
  for (const [name, bytes, message] of [
    ["corrupt.mlpiano", corrupt, "模型包的 SHA-256 校验失败，请重新获取原始文件。"],
    ["future.mlpiano", makePack({ abi: 9 }), "模型包与当前引擎版本不兼容，请选择兼容版本。"],
    ["wrong-count.mlpiano", makePack({ keys: 87 }), "模型包清单与内容不符，请检查格式和乐器参数。"],
  ]) {
    await select(name, bytes);
    await waitValue("最后错误", message);
    await selected.waitFor();
    await waitValue("就绪", "是");
    assert.equal(await page.evaluate(() => window.packDisconnects), 0);
    assert.equal(await page.evaluate(() => window.startedPack), undefined);
  }
  await page.getByLabel("下次启动的拾音机位").selectOption("inside/xy-cardioid");
  await page.waitForFunction(() => window.checkRoute?.capture === "inside/xy-cardioid");
  await selected.waitFor();
  assert.equal(await page.evaluate(() => window.packDisconnects), 0);
  const approved = await page.evaluate(() => {
    window.approvedModule = window.checkModule;
    return { checks: window.packChecks, route: window.checkRoute };
  });
  await page.getByRole("button", { name: "启动", exact: true }).click();
  await page.waitForFunction(() => window.packDisconnects > 0 && window.startedPack !== undefined);
  await waitValue("就绪", "是");
  assert.equal(await page.evaluate(() => window.startedPack), accepted.toString());
  const seen = await page.evaluate(() => ({
    reads: window.acceptedReads, reused: window.reusedModule, checks: window.packChecks, started: window.startedRoute,
  }));
  assert.equal(seen.reads, 1);
  assert.equal(seen.reused, true);
  assert.equal(seen.started.capture, "inside/xy-cardioid");
  assert.equal(seen.checks, approved.checks);
  assert.deepEqual(approved.route, seen.started);
  await waitValue("最后错误", "—");
  assert.deepEqual(pageErrors, []);
});

test("a failed device-rate recheck keeps the original keyboard playable", { timeout: 60000 }, async t => {
  const { page, pageErrors, waitValue } = await openLab(t, "physical-keyboard");
  await monitorKeyboardLoads(page);
  await page.getByLabel("全键盘模型文件（可选）").setInputFiles({
    name: "accepted.mlpiano", mimeType: "application/octet-stream", buffer: (await keyboardPackage())(),
  });
  await page.getByText("下次启动模型：accepted.mlpiano", { exact: true }).waitFor();
  const rate = await page.evaluate(() => {
    const sampleRate = window.checkRoute.sampleRate === 48000 ? 44100 : 48000;
    window.AudioContext = new Proxy(AudioContext, {
      construct(target, [options]) {
        return Reflect.construct(target, [{ ...options, sampleRate }]);
      },
    });
    const post = Worker.prototype.postMessage;
    Worker.prototype.postMessage = function (message, ...args) {
      if (message?.route?.sampleRate === sampleRate) {
        const bytes = message.bytes.slice(0);
        new Uint8Array(bytes)[bytes.byteLength - 2] ^= 1;
        message = { ...message, bytes };
      }
      return post.call(this, message, ...args);
    };
    return sampleRate;
  });
  await page.getByRole("button", { name: "启动", exact: true }).click();
  await waitValue("最后错误", "模型包的 SHA-256 校验失败，请重新获取原始文件。");
  await waitValue("就绪", "是");
  assert.deepEqual(await page.evaluate(() => [
    window.checkRoute.sampleRate, window.acceptedReads, window.packDisconnects, window.startedPack,
  ]), [rate, 1, 0, undefined]);
  await page.getByRole("button", { name: "当前音 · 点击或空格" }).click();
  await page.waitForFunction(() => Array.from(document.querySelectorAll("dt")).some(node =>
    node.textContent === "活动 voice" && Number(node.nextElementSibling?.textContent) > 0));
  assert.deepEqual(pageErrors, []);
});

test("a processor failure during replacement resume leaves the old keyboard playable", { timeout: 60000 }, async t => {
  const { page, pageErrors, waitValue } = await openLab(t, "physical-keyboard");
  await page.evaluate(() => {
    window.candidateClosed = false;
    window.oldDisconnected = false;
    const disconnect = AudioWorkletNode.prototype.disconnect;
    let replacement;
    AudioWorkletNode.prototype.disconnect = function (...args) {
      if (this !== replacement) window.oldDisconnected = true;
      return disconnect.apply(this, args);
    };
    window.AudioWorkletNode = new Proxy(AudioWorkletNode, {
      construct(target, args) {
        const context = args[0];
        const node = Reflect.construct(target, args);
        replacement = node;
        const close = context.close.bind(context);
        context.close = async () => {
          await close();
          window.candidateClosed = true;
        };
        Object.defineProperty(context, "state", { configurable: true, value: "suspended" });
        context.resume = async () => {
          delete context.state;
          node.dispatchEvent(new Event("processorerror"));
        };
        return node;
      },
    });
  });
  await page.getByRole("button", { name: "启动", exact: true }).click();
  await waitValue("最后错误", "AudioWorklet processor failed.");
  await page.waitForFunction(() => window.candidateClosed);
  assert.equal(await page.evaluate(() => window.oldDisconnected), false);
  await waitValue("就绪", "是");
  await waitValue("状态", "running");
  await page.getByRole("button", { name: "当前音 · 点击或空格" }).click();
  await page.waitForFunction(() => [...document.querySelectorAll("dt")].some(node =>
    node.textContent === "活动 voice" && Number(node.nextElementSibling?.textContent) > 0));
  assert.deepEqual(pageErrors, []);
});

test("a ready keyboard takes over even while the old device is closing", { timeout: 60000 }, async t => {
  const { page, pageErrors, waitValue } = await openLab(t, "physical-keyboard");
  await page.evaluate(() => {
    const close = AudioContext.prototype.close;
    AudioContext.prototype.close = function () {
      AudioContext.prototype.close = close;
      return new Promise(resolve => {
        window.finishOldClose = () => resolve(close.call(this));
      });
    };
  });
  await page.getByRole("button", { name: "启动", exact: true }).click();
  await page.waitForFunction(() => typeof window.finishOldClose === "function");
  await waitValue("就绪", "是");
  await page.getByRole("button", { name: "当前音 · 点击或空格" }).click();
  await page.waitForFunction(() => [...document.querySelectorAll("dt")].some(node =>
    node.textContent === "活动 voice" && Number(node.nextElementSibling?.textContent) > 0));
  await page.evaluate(() => window.finishOldClose());
  await waitValue("状态", "running");
  await waitValue("最后错误", "—");
  assert.deepEqual(pageErrors, []);
});

test("the full-keyboard lab meters stereo pressure from the configured microphones", { timeout: 60000 }, async t => {
  const { page, pageErrors, value } = await openLab(t, "physical-keyboard", "inside/xy-cardioid");
  await page.waitForFunction(() => [...document.querySelectorAll("dt")].some(node => node.textContent === "拾音传播延迟"));
  assert.ok(Number.parseInt(await value("拾音传播延迟").innerText()) > 0);
  assert.ok(Number.parseInt(await value("拾音滤波器存储").innerText()) > 0);
  await page.getByLabel("试奏琴键").selectOption("60");
  await page.getByRole("button", { name: "当前音 · 点击或空格" }).click();
  await page.waitForFunction(() => {
    const read = key => Number.parseFloat([...document.querySelectorAll("dt")].find(node => node.textContent === key)?.nextElementSibling?.textContent);
    return Math.abs(read("左右声道相关系数")) <= 1 && read("单声道折叠") <= 0;
  });
  const initialDelay = Number.parseInt(await value("拾音传播延迟").innerText());
  await page.getByRole("slider", { name: /离琴面高度/ }).press("End");
  await page.waitForFunction(delay => Number.parseInt([...document.querySelectorAll("dt")]
    .find(node => node.textContent === "拾音传播延迟")?.nextElementSibling?.textContent) > delay * 3, initialDelay);
  await page.getByRole("slider", { name: /指向琴面的位置/ }).press("End");
  await page.waitForFunction(() => [...document.querySelectorAll("label")].find(l => l.textContent.includes("指向琴面的位置"))?.querySelector("output")?.textContent === "1.00 m");
  assert.deepEqual(pageErrors, []);
});

test("keyboard switch diagnostics follow the last rendered pedal state", { timeout: 60000 }, async t => {
  const { page, pageErrors } = await openLab(t, "physical-keyboard");
  const clear = page.getByText(/上次检测时没有按住琴键/);
  await clear.waitFor();
  const toggle = page.getByRole("button", { name: "切换延音", exact: true });
  await toggle.click();
  await page.getByText(/上次检测到延音踏板，需要延后换琴/).waitFor();
  await toggle.click();
  await clear.waitFor();
  assert.deepEqual(pageErrors, []);
});

test("the full physical keyboard plays and releases the overlapping three-pedal gesture", { timeout: 60000 }, async t => {
  const { page, pageErrors, waitValue } = await openLab(t, "physical-keyboard");
  await page.getByRole("button", { name: /三踏板交叠/ }).click();
  await page.waitForFunction(() => {
    const positions = [...document.querySelectorAll("label")].filter(label => /^(Sustain|Sostenuto|Una corda) /.test(label.textContent.trim()));
    return positions.map(label => label.querySelector("input")?.value).join(",") === "0.5,1,0.75";
  });
  await waitValue("琴槌横移位置", "0%");
  await waitValue("C5 制音器抬升", "0%");
  assert.deepEqual(pageErrors, []);
});

test("the full C4 lab sweep pauses beyond the timing probe and cancels cleanly", { timeout: 60000 }, async t => {
  const { page, pageErrors, value, waitValue } = await openLab(t, "physical-c4");
  await page.getByRole("button", { name: "扫描 127 档力度" }).click();

  // The original eight-beat timing probe completes well before the 32-second
  // sweep. Pause must still freeze the actual audio sample clock afterward.
  await waitValue("Transport", "completed");
  assert.match(await page.locator('[aria-live="polite"]').innerText(), /扫描 \d+\/127/);
  await page.getByRole("button", { name: "暂停/继续" }).click();
  await waitValue("状态", "suspended");
  const pausedFrame = Number(await value("sample frame").innerText());
  const pausedProgress = await page.locator('[aria-live="polite"]').innerText();
  await delay(600);
  assert.equal(Number(await value("sample frame").innerText()), pausedFrame);
  assert.equal(await page.locator('[aria-live="polite"]').innerText(), pausedProgress);

  await page.getByRole("button", { name: "暂停/继续" }).click();
  await waitValue("状态", "running");
  await page.waitForFunction(frame => {
    const field = Array.from(document.querySelectorAll("dt")).find(node => node.textContent === "sample frame");
    return Number(field?.nextElementSibling?.textContent) > frame;
  }, pausedFrame);
  await page.getByRole("button", { name: "停止试听", exact: true }).click();
  await waitValue("累计输入能量", "0.000e+0 J");
  assert.equal(await value("queue overflow").innerText(), "0");
  assert.equal(await page.getByRole("button", { name: "扫描 127 档力度" }).isEnabled(), true);

  for (const gesture of ["松键", "同力度复奏", "半踏板", "复踏捕获"]) {
    await page.getByRole("button", { name: gesture, exact: true }).click();
    await page.waitForFunction(() => {
      const field = Array.from(document.querySelectorAll("dt")).find(node => node.textContent === "琴弦能量");
      return Number.parseFloat(field?.nextElementSibling?.textContent) > 0;
    });
    if (gesture === "半踏板") await waitValue("制音器抬升", "50%");
    await page.getByRole("button", { name: "停止试听", exact: true }).click();
    await waitValue("累计输入能量", "0.000e+0 J");
  }
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true,
    "contact diagnostics and velocity controls must fit a phone viewport");

  const engineSelector = page.getByRole("combobox").first();
  await engineSelector.selectOption("physical-octave");
  await waitValue("就绪", "是");
  await page.getByRole("button", { name: "C4–C5 半音阶" }).click();
  await page.waitForFunction(() => {
    const field = Array.from(document.querySelectorAll("dt")).find(node => node.textContent === "活动 voice");
    return Number(field?.nextElementSibling?.textContent) >= 3;
  });
  await page.getByLabel("试奏琴键").selectOption("72");
  for (const name of ["纯五度", "C 大三和弦", "长音 10 秒", "当前音 ppp–fff"]) {
    await page.getByRole("button", { name, exact: true }).click();
  }
  assert.equal(await value("queue overflow").innerText(), "0");

  await engineSelector.selectOption("physical-unison");
  await waitValue("就绪", "是");
  await page.getByLabel("试奏琴键").selectOption("72");
  await page.getByRole("button", { name: "当前音 · 点击或空格" }).click();
  await waitValue("活动 voice", "3");
  await page.getByRole("button", { name: "宽", exact: true }).click();
  assert.equal(await page.getByRole("slider", { name: /调谐倍率/ }).inputValue(), "2");
  await page.getByRole("button", { name: /等响度试听 A4/ }).click();
  assert.equal(await value("queue overflow").innerText(), "0");

  await engineSelector.selectOption("physical-board");
  await waitValue("就绪", "是");
  await page.getByRole("button", { name: "C 大三和弦", exact: true }).click();
  await page.waitForFunction(() => {
    const field = Array.from(document.querySelectorAll("dt")).find(node => node.textContent === "音板储能");
    return Number.parseFloat(field?.nextElementSibling?.textContent) > 0 && document.querySelectorAll("meter").length === 10;
  });
  assert.equal(await value("振动模态").innerText(), "10 / 10");
  await page.getByRole("button", {name: "同一和弦 · 断开琴桥"}).click();
  await waitValue("振动模态", "0 / 10");
  await waitValue("活动 voice", "6");
  await page.getByRole("button", {name: "同一和弦 · 接通琴桥"}).click();
  await waitValue("振动模态", "10 / 10");
  assert.equal(await value("queue overflow").innerText(), "0");

  await page.getByRole("button", { name: "静默按住 C5" }).click();
  await waitValue("C5 制音器抬升", "100%");
  await page.waitForFunction(() => {
    const field = Array.from(document.querySelectorAll("dt")).find(node => node.textContent === "C5 琴弦储能");
    return Number.parseFloat(field?.nextElementSibling?.textContent) > 0;
  });
  assert.equal(await value("C5 琴槌输入").innerText(), "0.000e+0 J");
  await page.getByRole("button", { name: "半踏板共鸣" }).click();
  await waitValue("C5 制音器抬升", "50%");
  assert.ok(Number(await value("共鸣观测帧").innerText()) > 0);
  await page.getByRole("button", { name: "中踏板捕获 C5" }).click();
  await waitValue("C5 制音器抬升", "100%");
  await waitValue("C5 制音器抬升", "0%");
  await engineSelector.selectOption("physical-keyboard");
  await waitValue("就绪", "是");
  const selector = page.getByLabel("试奏琴键");
  assert.equal(await selector.locator("option").count(), 88);
  const shift = page.getByRole("slider", { name: /Una corda/ });
  await shift.focus();
  await shift.press("End");
  await waitValue("琴槌横移位置", "100%");
  await selector.selectOption("60");
  await page.getByRole("button", { name: "当前音 · 点击或空格" }).click();
  await page.getByRole("button", { name: "释放全部" }).click();
  await waitValue("琴槌横移位置", "0%");
  await selector.selectOption("21");
  await page.getByRole("button", { name: "当前音 · 点击或空格" }).click();
  await page.waitForFunction(() => {
    const voices = Array.from(document.querySelectorAll("dt")).find(node => node.textContent === "活动 voice");
    return Number(voices?.nextElementSibling?.textContent) > 0;
  });
  await selector.selectOption("108");
  await page.evaluate(() => {
    window.actionMessages = [];
    const post = MessagePort.prototype.postMessage;
    MessagePort.prototype.postMessage = function (message, ...rest) {
      if (message?.sourceId === "lab-key-action") window.actionMessages.push(message);
      return post.call(this, message, ...rest);
    };
    window.restoreActionPort = () => { MessagePort.prototype.postMessage = post; };
  });
  const rate = Number.parseInt(await value("采样率").innerText(), 10);
  for (const [label, count, interval, hold, release] of [
    ["慢复奏 · 2 Hz", 6, 0.5, 0.08, 0.5], ["快复奏 · 8 Hz", 6, 0.125, 0.08, 0.5],
    ["慢松键 · 16", 1, 0, 0.4, 16 / 127], ["快松键 · 112", 1, 0, 0.4, 112 / 127],
  ]) {
    await page.getByRole("button", { name: label }).click();
    const events = await page.evaluate(() => window.actionMessages.splice(0));
    assert.equal(events.length, 2 * count);
    for (let i = 0; i < count; i++) {
      const [on, off] = events.slice(2 * i, 2 * i + 2);
      assert.deepEqual([on.kind, off.kind, on.note, off.note], [1, 2, 108, 108]);
      assert.equal(on.value, events[0].value);
      assert.equal(off.value, release);
      assert.equal(on.frame - events[0].frame, Math.round(i * interval * rate));
      assert.equal(off.frame - events[0].frame, Math.round((i * interval + hold) * rate));
    }
  }
  await page.evaluate(() => window.restoreActionPort());
  await page.getByRole("button", { name: "当前音 · 点击或空格" }).click();
  await waitValue("queue overflow", "0");
  const file = page.getByLabel("全键盘模型文件（可选）");
  await monitorKeyboardLoads(page);
  await file.setInputFiles({ name: "invalid.mlpiano", mimeType: "text/plain", buffer: Buffer.from("invalid") });
  await page.waitForFunction(() => document.body.textContent.includes("请检查 .mlpiano 文件"));
  await waitValue("就绪", "是");
  await page.getByRole("button", { name: "当前音 · 点击或空格" }).click();
  await page.waitForFunction(() => Array.from(document.querySelectorAll("dt")).some(node =>
    node.textContent === "活动 voice" && Number(node.nextElementSibling?.textContent) > 0));
  await file.setInputFiles(path.join(root, "fixtures/physical-keyboard/full-keyboard.mlpiano"));
  await page.getByText("下次启动模型：full-keyboard.mlpiano", { exact: true }).waitFor();
  await file.setInputFiles({ name: "large.mlpiano", mimeType: "text/plain", buffer: Buffer.alloc(1024 * 1024 + 1) });
  await page.waitForFunction(() => document.body.textContent.includes("超过 1 MiB"));
  await page.getByText("下次启动模型：full-keyboard.mlpiano", { exact: true }).waitFor();
  assert.equal(await page.evaluate(() => window.packDisconnects), 0);
  await page.getByRole("button", { name: "启动", exact: true }).click();
  await page.waitForFunction(() => window.packDisconnects > 0);
  await waitValue("就绪", "是");
  await page.getByRole("button", { name: "恢复内置模型" }).click();
  await page.getByText("下次启动模型：内置模型", { exact: true }).waitFor();
  await waitValue("就绪", "是");
  assert.equal(await file.inputValue(), "");
  await page.getByRole("button", { name: "启动", exact: true }).click();
  await waitValue("就绪", "是");
  // Switching back preserves the accepted default engine's controls.
  await engineSelector.selectOption("basic-piano");
  await waitValue("就绪", "是");
  assert.equal(await page.getByRole("heading", { name: "C4 琴槌与力度" }).count(), 0);
  assert.equal(await page.getByRole("button", { name: "C 大三和弦", exact: true }).isEnabled(), true);
  await page.getByRole("button", { name: "停止", exact: true }).click();
  await waitValue("就绪", "否");
  assert.deepEqual(pageErrors, []);
  console.log(JSON.stringify({ pausedFrame, pausedProgress, longSweepPauseVerified: true }));
});
