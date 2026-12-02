# 三款琴型共用的配对试奏 MIDI

这组文件供 #25 和 #33 执行专业钢琴规范 §18.3。每款 Moonlight 候选和对应的 Pianoteq 参考播放同一份 MIDI。六项行为各自保留结果，另用一段独立乐句匹配电平。三个交感共鸣文件构成一组对照。

| 文件 | 输入和要听的行为 |
| --- | --- |
| gain-anchor.mid | 8 个力度为 80 的音，用于比较前的电平校准。 |
| touch.mid | C2、C4、C6 各奏九档力度（8 至 127），听起音、响度和明亮度。 |
| decay.mid | A0、C4、C7 各按住 22 秒，比较尾音音色与可闻时间。 |
| unison.mid | A3、A4、E5 各保持 14 秒，听拍频和深度的变化。 |
| repetition.mid | C4 连击，每组 8 次，起音间隔分别为 500、250、125 和 83 毫秒。同组力度均为 80。 |
| pedal.mid | C4 单音和 C3–G3–E4 和弦各做五档踏板深度和三组复踏。CC64 逐值移动，完全抬起后分别保持抬起、40 毫秒后开始复踏、160 毫秒后开始复踏。 |
| resonance-struck-only.mid | 只弹激励音，记录松键后的尾音。 |
| resonance-receiver-only.mid | 独立检查接收键的静默按键映射，三个接收音的按键速度字节均为 1。 |
| resonance-receiver-and-strike.mid | 按住接收键后敲击激励音。三组激励／接收音为 C3／C4、C4／C5、G3／D5。与另外两组共享事件时刻和 26 秒结束时间。 |

### 回放设置

文件采用单轨标准 MIDI、通道 1、每四分音符 500 tick、120 BPM，每 tick 恰为 1 毫秒。所有离键均使用带速度字节的 Note Off。每个文件从全新复位的乐器状态开始，完整保留 CC64、相同时间事件的先后顺序和轨道末尾的静默。导入时关闭力度压缩、量化、踏板开关化和自动归一化。各段入口、时长、事件数及 SHA-256 见 [manifest.json](manifest.json)。

先在两端核验音高、调律、触键映射、连续踏板映射与可比的干声拾音。以同一电平测量法播放 gain-anchor，在同一播放链上为两端分别确定一个固定增益，记录原始电平、增益、余量及设备。整组使用这两个增益。若出现削波，修正播放链并重新校准该组。保留固定增益后的整段动态。

两个录音目录各放九份与 MIDI 同名的线性 PCM 或浮点 WAV，例如 `gain-anchor.wav` 与 `pedal.wav`。按登记的起点与时长导出，双方使用同样的采样率（44.1 或 48 kHz）和单声道或双声道布局。事先选定双方共用的锚段目标响度，使用以下命令生成可播放的配对文件。以下 −24 LUFS 是命令示例，正式试验应记录实际采用的值。

```sh
python -m tools.acoustics.listening_gain work/candidate-wav work/reference-wav --target-lufs -24 --output work/matched-pair
```

`first/` 和 `second/` 各含九份浮点 WAV。每端仅以自己的锚段计算一个增益，整组所有采样使用同一乘数，静音对照也原样参与。工具复测锚段，若数字电表偏离目标超过 0.01 LU，或任何曲目触及数字满幅，本次整组生成失败。组织者可从 `levels.json` 追溯 MIDI 清单、输入与输出文件哈希、两个锚段的原始及匹配后 LUFS、增益和每段采样峰值。设备音量、模拟播放链余量、实际输入事件和干声设置须随试验登记。组织者另行随机分配盲评顺序，并单独保存身份对应表。

### 静默按键的有效性

标准 MIDI 1.0 没有通用的“只抬制音器”消息。力度 1 是本组约定的接收键输入。测试方须分别证明接收键在两端确实抬起制音器，并确认 receiver-only 段没有可辨的琴槌击弦。可用引擎或控制器诊断核对键与制音器状态，记录测试时采用的映射、独奏对照和判断结果。力度 0 的 Note On 会被解释为离键。某端无法表达静默按键时，将该任务记为缺测，保留三组输入和可用结果。

### 参考配置与盲评

本机可执行文件和公开命令行版本输出对应 Pianoteq **9.1.2/20260210**，SHA-256 为 `620ba6d53808994e0a9fa999a7e060780e36daeb27693d5f249d0ad6df3f1eda`。本机预设目录列出以下选择，供测试方在确认授权和干声配置后登记。

| Moonlight 目标 | 本机目录中的参考预设候选 |
| --- | --- |
| Concert Grand Neutral | NY Steinway D Classical |
| Studio Warm Voicing | NY Steinway D Warm |
| Bright Upright | U4 Tall |

正式登记时，逐项填写实际授权琴包、预设和版本、调律、触键及踏板映射、麦克风／房间、固定增益、候选提交和模型包哈希。以上名称是待核验的选择。目录可见性只能证明产品列出了该预设。听候选结果前，按琴型和行为登记任务、评分锚点、数值容差及其依据、重复次数和区间判定方法。测试组织者保存随机分组密钥，听者使用匿名标识。配对回放之外，还须在同一控制器上完成隐藏品牌的真实试弹。输入文件自身没有评分或验收结论。

在仓库根目录使用已安装的分析依赖运行 `python -m tools.acoustics.listening_midi --output work/paired-midi-v1` 可重建文件。运行 `python -m unittest discover -s tests/acoustics -p test_listening_midi.py` 可核对全部输入。

Moonlight 离线宿主可用 `python -m tools.acoustics.listening_replay pedal.mid --rate 48000 --output work/listening/pedal.csv` 转换已登记文件。转换器校验 MIDI 哈希，按最近采样帧映射事件，半帧向后取整，并保留同帧事件顺序。使用支持对应事件和音域的引擎，把 CSV 作为 `moonlight-render --events` 的输入，按清单时长渲染。两个含接收键的文件须显式选择 `--receiver-mapping silent-key` 或 `--receiver-mapping midi-velocity`。前者触发物理引擎的无槌按键，后者保留普通的力度 1 击键以便诊断。两端的静默资格仍须按上节核验。
