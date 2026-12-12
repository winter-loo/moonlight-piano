self.onmessage = async ({ data: { file, sampleRate } }) => {
  try {
    if (!file.size || file.size > 1024 * 1024) throw new Error("模型文件为空或超过 1 MiB。");
    const response = await fetch("/audio/moonlight_wasm.wasm", { cache: "no-store" });
    if (!response.ok) throw new Error(`无法加载物理引擎（HTTP ${response.status}）。`);
    const { instance } = await WebAssembly.instantiate(await response.arrayBuffer(), {});
    const api = instance.exports;
    if (api.moonlight_engine_abi_version() !== 8) throw new Error("模型校验器与引擎版本不一致，请重新构建并刷新。");
    const pointer = api.moonlight_keyboard_pack_buffer(file.size) >>> 0;
    if (!pointer) throw new Error("内存不足，无法校验全键盘模型。");
    const bytes = await file.arrayBuffer();
    new Uint8Array(api.memory.buffer, pointer, bytes.byteLength).set(new Uint8Array(bytes));
    const status = api.moonlight_keyboard_init_pack(sampleRate, 0x243f6a88, 0x85a308d3);
    if (status === 1) throw new Error("无法读取全键盘模型包，请检查 .mlpiano 文件的格式和参数。");
    if (status === 3) throw new Error("模型包的 SHA-256 校验失败，请重新获取原始文件。");
    if (status === 4) throw new Error("模型包与当前引擎版本不兼容，请选择兼容版本。");
    if (status === 5) throw new Error("模型包清单与内容不符，请检查格式和乐器参数。");
    if (status !== 0) throw new Error(`无法在 ${sampleRate} Hz 下构建全键盘模型（${status}）。`);
    self.postMessage({ ok: true });
  } catch (error) {
    self.postMessage({ ok: false, message: error instanceof Error ? error.message : String(error) });
  }
};
