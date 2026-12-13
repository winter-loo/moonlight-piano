import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:net";
import path from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import test from "node:test";
import { chromium } from "playwright";

const root = path.resolve(import.meta.dirname, "../..");

async function openLab(t, engineId, capture) {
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
  await page.getByRole("button", { name: "启动", exact: true }).click();
  const value = label => page.getByText(label, { exact: true }).locator("..").locator("dd");
  const waitValue = (label, expected) => page.waitForFunction(({ label, expected }) => {
    const field = Array.from(document.querySelectorAll("dt")).find(node => node.textContent === label);
    return field?.nextElementSibling?.textContent === expected;
  }, { label, expected });
  await waitValue("就绪", "是");
  return { page, pageErrors, value, waitValue };
}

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

test("the full physical keyboard plays and releases the overlapping three-pedal gesture", { timeout: 60000 }, async t => {
  const { page, pageErrors, waitValue } = await openLab(t, "physical-keyboard");
  const level = page.getByRole("slider", { name: /机械声音量/ });
  const wear = page.getByRole("slider", { name: /机构磨损/ });
  const pedals = page.getByRole("button", { name: "依次踩放三个踏板" });
  assert.equal(await level.inputValue(), "0");
  assert.equal(await pedals.isDisabled(), true);
  await level.press("End");
  await wear.press("End");
  await pedals.click();
  await page.waitForFunction(() => [...document.querySelectorAll("label")].some(label =>
    label.textContent.trim().startsWith("Sustain ") && label.querySelector("input")?.value === "1"));
  await page.getByRole("button", { name: /三踏板交叠/ }).click();
  await page.waitForFunction(() => {
    const positions = [...document.querySelectorAll("label")].filter(label => /^(Sustain|Sostenuto|Una corda) /.test(label.textContent.trim()));
    return positions.map(label => label.querySelector("input")?.value).join(",") === "0.5,1,0.75";
  });
  await waitValue("琴槌横移位置", "0%");
  await waitValue("C5 制音器抬升", "0%");
  assert.equal(await level.inputValue(), "1");
  assert.equal(await wear.inputValue(), "1");
  await page.getByRole("button", { name: "关闭机械声" }).click();
  assert.equal(await level.inputValue(), "0");
  assert.equal(await pedals.isDisabled(), true);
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
  await page.evaluate(() => {
    const disconnect = AudioWorkletNode.prototype.disconnect;
    window.packDisconnects = 0;
    AudioWorkletNode.prototype.disconnect = function (...args) {
      window.packDisconnects++;
      return disconnect.apply(this, args);
    };
  });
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
