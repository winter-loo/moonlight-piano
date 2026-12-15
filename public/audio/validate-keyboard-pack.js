self.onmessageerror = () => self.postMessage({ ok: false, code: "input-clone-error" });

self.onmessage = async ({ data }) => {
  try {
    const { bytes, wasmModule, wasmBytes, route } = data;
    if (!(bytes instanceof ArrayBuffer) || !bytes.byteLength || bytes.byteLength > 1024 * 1024) {
      throw new Error("模型文件为空或超过 1 MiB。");
    }
    const { sampleRate, capture, seedLo, seedHi } = route;
    const instance = wasmModule
      ? await WebAssembly.instantiate(wasmModule, {})
      : (await WebAssembly.instantiate(wasmBytes, {})).instance;
    const api = instance.exports;
    if (api.moonlight_engine_abi_version() !== 8) throw new Error("模型校验器与引擎版本不一致，请重新构建并刷新。");
    if (!api.moonlight_keyboard_pack_buffer || !api.moonlight_keyboard_init_pack) throw new Error("请重新构建音频引擎以加载模型文件。");
    const pointer = api.moonlight_keyboard_pack_buffer(bytes.byteLength) >>> 0;
    if (!pointer) throw new Error("内存不足，无法校验全键盘模型。");
    new Uint8Array(api.memory.buffer, pointer, bytes.byteLength).set(new Uint8Array(bytes));
    let status;
    if (capture === undefined) {
      status = api.moonlight_keyboard_init_pack(sampleRate, seedLo, seedHi);
    } else {
      const [placement, layout, extra] = capture.split("/");
      const position = ["performer", "inside", "audience"].indexOf(placement);
      const pattern = ["spaced-omni", "xy-cardioid"].indexOf(layout);
      if (extra !== undefined || position < 0 || pattern < 0) throw new Error("无法识别拾音机位。");
      if (!api.moonlight_keyboard_init_capture || !api.moonlight_capture_move || !api.moonlight_capture_info) {
        throw new Error("请重新构建音频引擎以启用可移动麦克风。");
      }
      status = api.moonlight_keyboard_init_capture(sampleRate, seedLo, seedHi, 1, position, pattern);
    }
    if (status === 1) throw new Error("无法读取全键盘模型包，请检查 .mlpiano 文件的格式和参数。");
    if (status === 3) throw new Error("模型包的 SHA-256 校验失败，请重新获取原始文件。");
    if (status === 4) throw new Error("模型包与当前引擎版本不兼容，请选择兼容版本。");
    if (status === 5) throw new Error("模型包清单与内容不符，请检查格式和乐器参数。");
    if (status !== 0) throw new Error(`无法在 ${sampleRate} Hz 下构建全键盘模型（${status}）。`);
    self.postMessage({ ok: true, size: bytes.byteLength, route });
  } catch (error) {
    self.postMessage({ ok: false, message: error instanceof Error ? error.message : String(error) });
  }
};
