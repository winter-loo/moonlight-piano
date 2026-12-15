# §18.3 配对听评工作流程

这份说明供组织者和独立保管人使用。工具支持一种可选的预登记设计。每位参与者做匿名回放，钢琴演奏者另做随机顺序的隐藏品牌试弹。回放和试弹各自计算区间，每款琴的每项行为必须两边都在容差内。听评负责人须在听候选结果前确认这种设计和评分尺度合用。采用其他经批准的设计时，保存原方案及相应的独立分析，不能看到结果后换算法。

## 准备材料

将研究目录保存在仓库以外，限制访问，保留原始文件。命令中的 `STUDY` 是研究目录，`concert-grand`、`studio-warm`、`bright-upright` 是其三个子目录。以下以第一款为例，每款单独操作。

按[配对 MIDI](../../fixtures/listening/paired-midi-v1/README.md)的同一事件时钟，在已获准的两端录制每个刺激和校准句。确认静默接收键确实抬起制音器，独奏时没有可辨的击弦声。记录控制器映射与两端证据。用 `listening_gain` 把固定增益系列输出到各自的 `series/`。琴型、拾音、增益、控制器设置和匿名码表只交给组织者。Pianoteq 不参与参数辨识，原始回答和商业录音不得提交到仓库。

```sh
python -m tools.acoustics.listening_review STUDY template concert-grand
```

命令在对应目录创建 `protocol.json`，不覆盖已有文件。模板故意不填授权结论、评分锚点、感知容差、理由、置信度和人数。组织者需要填写以下内容。

- 在 `moonlight` 里写明 40 位提交、琴包标识和原文件 SHA-256。在 `pianoteq` 里登记精确版本及构建、乐器、预设和可核实的授权记录编号。分别记录调律、力度和踏板映射、麦克风、房间和宿主版本。用 `moonlightArm` 指明候选是 `first` 还是 `second`。
- `dryCaptureComparison` 说明干声拾音为什么可比。`silentKeyEvidence` 指向两端的无槌抬制音器证据。`playingProtocol` 写清现场盲切、顺序、固定增益、预热、复位和异常记录方法。
- `participants` 按不含姓名的短码登记。下例只说明字段形式。每位参与者使用独立编码。安排不同类型的键盘、高分辨率踏板和各类播放设备，单人配对的两端使用相同设备。

```json
{
  "p01": {"role":"pianist","playbackDevice":"设备编号","controller":"键盘编号","pedal":"踏板编号"},
  "m01": {"role":"producer","playbackDevice":"设备编号"}
}
```

- 对 `tasks` 下的每项行为分别填写试奏与回放任务、可做差的评分尺度上下界、两个不同的文字锚点、对称感知容差半宽 `margin`、感知依据 `rationale`、两种方式各自的重复数、判定方法和区间置信度。容差和区间使用同一评分单位。不得根据正式候选结果选择这些值。先评估样本量和多重比较对结论的影响。
- 本工具的 `method` 值为 `paired-participant-median-sign-v1`。每次以月光减去 Pianoteq，先对一个人的重复分差取中位数，再对独立参与者取中位数。按登记的 `confidence`（0 与 1 之间的小数）构造双侧等尾符号区间。对 n 个人的有序结果取第 k 和第 n+1−k 个，选择满足下式的最大 k。相同评分保留全部秩。覆盖率针对单项、单种方式，在参与者独立同分布且连续时达到计算值，有中位数同分时可偏保守。

```text
1 − 2 × sum(C(n, j), j = 0 … k−1) / 2^n ≥ confidence
```

## 发放前冻结

```sh
python -m tools.acoustics.listening_review STUDY check concert-grand
python -m tools.acoustics.listening_review STUDY issue concert-grand --pin PROTOCOL_SHA256
```

先核对第一条命令报告的摘要。独立保管人应在任何人听候选前，将方案、播放设置、刺激清单、两端校准与拾音资料和该摘要加时间戳归档。第二条命令用归档的摘要发放，生成 `sessions/issued.json` 和每人的 `playback`、演奏者的 `playing` 子目录。将发放摘要及密钥文件另行封存。程序检查登记文件、两端固定增益记录、MIDI、音频摘要和格式。除允许无声的接收键独奏外，全零或两端完全相同的 PCM 都会被拒绝。软件无法证明采集端实际使用的 MIDI、授权、动作和声学设置，须核对采集日志。

每场只交付 `participant/` 和去掉品牌的评分说明。保管人保留 `organizer/`。回放由听者按 `order.json` 每组先 A 后 B。试弹由隐蔽的切换人员依照该场私有顺序键切换真实乐器，试弹目录没有代替演奏的音频。按原行序在 `responses.csv` 填写 A、B 两个十进制分数和观察。遇到无法评分时保留原行并留空，禁止以零分或同分替代缺测。

## 实施记录和解盲

每场的 `participant/` 旁另存 `observation.json`。记录该场私有 `key.json` 摘要 `keySha256`、见证记录编号 `witnessRecord`、实际播放设备 `device`，如实填写布尔项 `brandHidden`、`orderFollowed`、`fixedLevels`。真人试弹还要记录 `controllerA`、`controllerB`、`pedalA`、`pedalB`。不符或未证实的情况保留并阻塞。先由独立保管人锁定原始答卷、实施记录和文字意见，再计算封存摘要，不可提前解盲。

```sh
python -m tools.acoustics.listening_review STUDY seal concert-grand --pin ISSUED_SHA256
```

将三款琴的摘要与发布清单交叉核对。由保管人按琴型短码建立私有 `pins.json` 对象，每款包含 `protocolSha256`、`issuedSha256`、`sealedSha256` 和从拟发布版本独立取得的 `commit`、`packId`、`packSha256`。保存该文件本身的 SHA-256。文件哈希只能发现字节变化，不能证明冻结时间、实施记录真实性或保管独立性。

```sh
python -m tools.acoustics.listening_review STUDY review pins.json --pin MANIFEST_SHA256 --output report.json
```

报告逐琴型逐行为显示两种方式的参与者人数、差异估计、区间和可达覆盖率。区间完全落入闭区间 [−margin, margin] 记为 `within`，完全在外记为 `outside`，部分重叠或样本量无法达到登记置信度记为 `inconclusive`。缺资料或材料不匹配记为 `missing`，查看相应错误和原始记录。整套评分录音跨琴型重复也会阻塞。单一方式失效足以阻塞该项。模板、发放、封存和报告均拒绝覆盖。

本程序在 18 项未全部落入容差或人数少于每款八名演奏者和三名制作人员时以非零状态退出。它无法验证资质和身份独立性。通过计算后仍要审核原始意见和问题集中点、整体专业评分、制作工程、实际设备覆盖、其他参考、授权和外测隔离。任何统计结果都不能单独关闭 #33 或 #35。
