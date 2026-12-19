# 02 · MTP 投机解码：P100 上最大的提速杠杆

## 一句话结论

MTP(Multi-Token Prediction)是 Qwen4 模型自带的 draft layer,做投机解码。**在 P100 上,it works,而且是我们试过的最大提速项:44 → 53~60+ tok/s。**

## 我们犯过的错(请先读这段)

我们一度基于源码里两处线索宣布"MTP 对 P100 是负优化、44 tok/s 就是天花板":

1. 日志里 `drafts accepted 0 of 0`、`+0 MiB for the draft head` → 我们归因为"P100 不支持"
2. 源码 `QWEN4_SLOWER_ARCHS={sm_60,...}` → 我们以为所有投机解码在 P100 都慢
3. `--spec` 加宽的基准 "4~16% slower" → 我们套用到了 MTP 场景

**全错。** 真实原因:

| 误判 | 真相 |
|:--|:--|
| `0 of 0` = 硬件不支持 | 我们**自己的启动命令没传 `--mtp`,也没准备 draft layer**——没有草稿可测,不是草稿被拒 |
| `QWEN4_SLOWER_ARCHS` 针对所有投机解码 | 它只针对 **DFlash2(外部草稿器)**;MTP 是**模型自带 draft layer**,两个不同机制 |
| `--spec` 基准适用 MTP | 那个基准是在**没有 draft layer** 前提下测的,不能跨场景套用 |

> 🟢 **方法论教训**:观测到"功能未生效"时,第一步检查"我是否真的启用了它",而不是推断"硬件不支持"。源码 benchmark 都有明确前提,禁止跨机制推广。

## 正确配置

### 1. 生成 MTP runtime

用 Strata 官方工具:

```bash
# 从 ModelScope 镜像取 Qwen4 MTP 权重(Q8_0),逐 tensor SHA256 校验
python tools/mtp_fetch.py --output /tmp/mtp-weights

# 打包成 tensor GGUF 再生成 runtime
python tools/mtp_pack.py --experts q8_0 --input ... --output ...
python tools/mtp_rt.py --input ... --output /path/to/Qwen4-35B-A3B/mtp-rt
```

产出两个文件,放到模型目录下的 `mtp-rt/`:

```
dense.bin     69,106,688 B
experts.bin  855,638,016 B
```

🔴 官方权重有固定 revision,请使用工具默认值,别手动换来源。校验不通过就不要用。

### 2. 写配置

在 launch JSON 里加:

```json
{
  "drafting": "mtp",
  "qwen4_mtp": "/path/to/Qwen4-35B-A3B/mtp-rt",
  "qwen4_mtp_mode": "on",
  "qwen4_mtp_spec": 3
}
```

引擎实收参数:`--mtp /path/.../mtp-rt --spec 3 --spec-min-p 0.5`

### 3. 卸载并重新加载模型

🔴 **运行中的引擎不会热应用配置**。改完必须卸载模型再重新加载。桌面端加载模型时可能把 UI 默认值写回配置,改完用 `findstr`/`grep` 核对三键:

```bash
grep -iE '"drafting"|"qwen4_mtp"|"ui_vision_enabled"' /path/to/launch.json
```

### 4. 验证 MTP 真的在工作

```bash
curl -s http://127.0.0.1:8080/metrics | grep -iE 'drafting|mtp_max'
# 期望: "drafting":"mtp", "mtp_max":3
```

引擎日志应有这些行:

```
strata mtp: draft layer loaded (native Q8_0/Q8_0), 929 MiB of VRAM
+7 MiB for the draft head
MTP windows up to 3 tokens, window sizes 1,2,3,4,5,12
drafts accepted 33 of 34        ← 接受率高才是真在工作
```

短测接受 33/34(97%),对比纯 suffix drafts 的 79/336(23.5%),差距明显。

## --spec 2 ≠ MTP

这是最容易混淆的一点:

- Strata 原生 pack **纯 decode 也需要** `--spec 2`
- 所以看到 `--spec 2` 不代表 MTP 开了
- 真启用必须设 `qwen4_mtp`(且 `qwen4_mtp_mode != off`)或传 `--mtp`

## 提速幅度与边界

| 配置 | 速度 |
|:--|:--|
| 无 MTP 短提示 | 44.2 tok/s |
| 无 MTP 长 thinking 整轮均值 | ~31.7 tok/s |
| MTP 短/正式回答 | 40~53 tok/s |
| MTP 峰值 | 53~60+ tok/s |

专家缓存:MTP 关闭时约 4831 槽,开启后约 4327 槽(给了 draft layer 一些显存),但命中率仍在 96~97%。

**别再试的方向**(我们验证过是负优化):
- DFlash2 外部草稿器:源码 `QWEN4_SLOWER_ARCHS` 明确在 sm_60 上慢 16~24%
- 加大 `--spec`:没有 draft layer 时反而慢 4~16%

## 回滚

保留一份改配置前的 launch JSON 备份。想回到无 MTP 基线,把 `drafting` 改回默认值并卸载重载即可。配置改动不影响模型文件本身。
