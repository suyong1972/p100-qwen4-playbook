# 06 · IQ4_XS 部署与速度实测（P100 专版）

> 本篇是 [主手册](../README.md) 的量化专题：把 `Qwen4-35B-A3B-UD-IQ4_XS` 在 Tesla P100 16GB 上的**部署步骤**和**速度实测**完整公开。
> 数据来自 2026-12-20 的压测与 2026-12-21 的复测，不是理论推测。路径、IP、账号均已脱敏。

## 一句话结论

**IQ4_XS 在 P100 上比 Q4_K_M 快约 50%：常规 decode 60~70 tok/s，MTP 拉满时接近 90 tok/s，实时瞬时峰值可上探 100~120 tok/s，1M 上下文可用。**
代价是部署多三步本地 prepare，且必须注册一个专属 launch profile。

| 指标 | 实测值 |
|:--|:--|
| 单请求 decode 峰值（12-20 压测） | **69.5 tok/s**（短提示、MTP 接受率 80%） |
| 单请求 decode 均值（12-20 压测） | **64.2 tok/s**（5 轮） |
| decode 理论上限（MTP 接受率 100%） | **89.6 tok/s** |
| 实时 Decode now（12-21 Monitor 截图） | **104.2 tok/s**（GPU 100%，见下图） |
| 实时瞬时峰值（12-21 观测） | **~123 tok/s**（瞬时尖峰，非稳定值） |
| 长会话 thinking 平均 | **~89 tok/s**（稳定输出 1600+ 秒） |
| 长上下文 prefill | **647.9 tok/s**（约 20k token 输入） |
| 显存占用 | 约 14.6~15.1 GiB / 16 GiB |
| 上下文 | 1,048,576（1M，已验证） |

![12-21 Strata Monitor 实时速度截图](assets/strata-monitor-20261221.png)

> 上图为 2026-12-21 Strata Monitor 面板实测截图：`Decode now 104.2 t/s`、`Prefill this request 354 t/s`、
> `GPU load 100%`（Tesla P100-PCIE-16GB，63°C，143W）、模型 `qwen4-35b-a3b-ud-iq4_xs` / 1M context。
> 面板下方 `Decode avg 37.3 t/s` 是**整个长会话（含思考/等待/多轮）的平均**，与单请求瞬时值不是一个口径——看速度要看 `Decode now`。

## 环境基线

- GPU：Tesla P100-PCIE-16GB（sm_60，Pascal），CUDA 12 引擎
- CPU：Xeon E5-2673 v3（12C24T，AVX-2，无 AVX512）
- 系统：Windows 11
- 引擎：Strata（官方 sm60 引擎 `strata-q4-lite 0.1.84`），MTP + 视觉均加载
- 模型：`Qwen4-35B-A3B-UD-IQ4_XS`（2 分片，约 32GB）
- 服务端口：本地 8080（OpenAI 兼容 `/v1`）

> ⚠️ 本文的 IQ4_XS 是 Unsloth 动态量化版。它和 Q4_K_M 的差异主要在专家/主干张量，PLE 大表两者相同——所以提速来自更小的权重体积，而非架构变化。

## 部署：比 Q4_K_M 多三步 prepare

Q4_K_M 可以用 `--model-path` 原地加载；**IQ4_XS 不行**，必须先本地 prepare 成 Strata 的 trunk + pack 格式。

### 1. 拆出 trunk

```bash
python tools/qwen4_split_gguf.py \
  --gguf /path/to/Qwen4-35B-A3B-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf \
  --out  /path/to/strata-data/models/qwen4-35b-a3b/prepared/UD-IQ4_XS/trunk40-UD-IQ4_XS.gguf
# 预期：1021 tensors，trunk 约 19.9 GB
```

### 2. 打包成 pack

```bash
python tools/iq_pack.py \
  --gguf /path/to/.../trunk40-UD-IQ4_XS.gguf \
  --out  /path/to/strata-data/packs/qwen4-35b-a3b-ud-iq4_xs \
  --compat-bf16
# 预期：901 tensors，382 converted
```

### 3. 复用专家路由表 + 注册 profile

专家路由统计（`expert-profile-40x256.bin`）与量化无关，直接从 Q4_K_M 的 pack 复制过来即可。

🔴 **最容易踩的坑**：host 启动报 `profile is not saved`。
原因是 Q4_K_M 的 profile 早已注册，而 IQ4_XS 是新 profile，**必须先注册**：

```bash
python strata.py profile create launch-ud-iq4_xs-1m \
  --from-config /path/to/launch/ud-iq4_xs-1m.json
```

profile 配置从 Q4_K_M 复制后改路径（pack / prepared / ple-gguf / expert-profile / vision.model），
并保留 `drafting:"mtp"`、`qwen4_mtp`、`ui_vision_enabled:true`、1M context 等关键项。

### 4. 启动

```bash
python -m strata_control.runtime \
  --host launch-ud-iq4_xs-1m \
  --shutdown-timeout 30 --startup-wait 300
```

🔴 同样要用独立进程组启动常驻服务（见 `scripts/start_detached.py`），不要用 agent 后台任务，否则 CLI 退出后引擎会被回收。

验证：

```bash
curl -s http://127.0.0.1:8080/health
# {"status":"ok","model":"qwen4-35b-a3b-ud-iq4_xs","max_context":1048576,"images":true,...}
```

## 压测方法

为了冲峰值，统一条件：

- `temperature: 0`（消除采样随机性）
- `chat_template_kwargs:{"enable_thinking":false}`（关思考，避免长提示 thinking 拖到超时）
- 三档提示：短提示 / 中等提示 / 约 20k token 长提示
- 三种负载：单请求、并发 2/4/8/16、长上下文
- 每组单请求跑 5 轮取峰值/均值/最低

数据直接取 API 返回的 `timings` 字段（`predicted_per_second` = decode，`prompt_per_second` = prefill），与前端测速页口径一致。

## 实测数据

### 单请求 decode（5 轮 × 512 token）

| 轮次 | decode | MTP 接受率 |
|:--|--:|--:|
| 1 | 55.2 tok/s | 67% |
| 2 | **69.5 tok/s** | 80% |
| 3 | 62.1 tok/s | 71% |
| 4 | 67.6 tok/s | 78% |
| 5 | 66.7 tok/s | 76% |
| **峰值 / 均值 / 最低** | **69.5 / 64.2 / 55.2** | — |

### MTP 接受率决定峰值

这是本次压测最重要的发现：**decode 速度几乎完全由 MTP 接受率决定**。

| 输出类型 | MTP 接受率 | decode |
|:--|--:|--:|
| 字典序数数（高度可预测） | **100%**（1364/1366） | **89.6 tok/s** |
| 中等提示正常回答 | 72~80% | 62~69 tok/s |
| 中文长文连续生成 | 46% | 53.7 tok/s |

→ 想再提速只能提高接受率，换量化版本解决不了。这也是为什么"理论上限 89.6"只在可预测输出下出现。

### 12-21 复测：实时速度再上台阶

12-21 在日常使用（非压测脚本）中观察到速度比 12-20 明显更快，Strata Monitor 面板数据：

| 观测项 | 数值 | 口径 |
|:--|--:|:--|
| Decode now（截图时刻） | **104.2 t/s** | 瞬时值，截图佐证 |
| 实时瞬时峰值 | **~123 t/s** | 用户端观测到的尖峰，转瞬即逝；连续抓帧在 71~104 波动 |
| 长会话 thinking 平均 | **~89 t/s** | 引擎日志连续 1600+ 秒稳定输出 |
| Prefill this request | 354 t/s | 单次请求（历史 max 630） |
| GPU 占用 | 100% | P100，63°C / 143W / 14.6 GiB |

**为什么单体速度更高**：12-20 的 69.5 是"短提示 + MTP 接受率 80%"的压测值；12-21 是在 prompt 高度复用（`Prompt reused 95%`）+ 引擎预热充分的状态下，MTP 接受率和调度都进入最佳区间，所以 `Decode now` 能长时间站在 90~104，偶发尖峰触及 120+。
→ 这与 "MTP 接受率决定峰值" 的结论一致：**换量化到不了这个速度，是引擎状态 + 提示可预测性把接受率推上去了**。

> ⚠️ 口径提醒：`Decode now` 是瞬时值，会随输出内容波动；`Decode avg` 是整段会话平均（含等待/思考），数值天然低。比较速度时必须对齐口径，别拿瞬时峰值对比会话均值。

### 并发吞吐：8 并发是拐点

| 并发数 | 系统总吞吐 | 说明 |
|:--|--:|:--|
| 1 | ~65 tok/s | 单请求基线 |
| 2 | 62~64 tok/s | 与单请求相同 |
| 4 | 64~67 tok/s | 与单请求相同 |
| 8 | 65~67 tok/s | 与单请求相同 |
| **16** | **35 tok/s** | 🚨 请求排队堆积，进程崩溃 |

**关键结论**：并发 2/4/8 的总吞吐和单请求几乎一样——引擎是串行处理的，堆并发只增加排队延迟、不增总产量。
**16 并发直接把服务压崩**：末位请求 wall time 116 秒，之后所有请求 decode 掉到个位数，最终进程退出、显存释放。

> ⚠️ 这不是 IQ4_XS 的问题，是 Strata 的并发特性。**别拿 16 并发压测，会崩服务。**

### 长上下文

| 场景 | 速度 |
|:--|--:|
| 约 20k token 输入 prefill | **647.9 tok/s** |
| 1M context | 已验证可用（加载正常，未做满 1M 压测） |

## 与 Q4_K_M 对比

| 项目 | Q4_K_M | IQ4_XS | 差异 |
|:--|--:|--:|:--|
| 体积 | 35.2 GB | 32.0 GB | -3.2 GB |
| decode（无 MTP 基线） | 44.2 tok/s | — | — |
| decode（MTP 常规） | 40~53 tok/s | **60~70 tok/s** | 🟢 约 +50% |
| decode（MTP 峰值） | 53~60+ tok/s | **~90 tok/s**（压测）/ **104 t/s**（实时截图） | 🟢 约 +50%~100% |
| decode（瞬时尖峰） | 60+ tok/s | **~123 tok/s**（12-21 观测） | 🟢 预热充分时可触及 |
| 部署难度 | 原地加载 | 需 3 步 prepare + 注册 profile | 🔴 略高 |
| 中文质量 | 略优 | 略低 | 轻微 |

**结论**：如果追求速度、愿意多做三步 prepare，IQ4_XS 值得换；如果图省事、看重中文质量，Q4_K_M 够用。

## 复现脚本

压测脚本已脱敏放在 `scripts/benchmark.py`，改 `BASE_URL` 和 `MODEL_ID` 即可复现。

```bash
python scripts/benchmark.py --url http://127.0.0.1:8080 --model qwen4-35b-a3b-ud-iq4_xs
```

## 免责声明

- 本文是个人实测经验分享，不是官方文档；Strata/模型行为可能随版本变化。
- 速度数据强依赖提示内容、回答阶段、MTP 接受率，比较配置时必须固定变量，否则不可比。
- 16 并发压测会导致服务崩溃，请勿在生产环境模仿。
- 模型权重、MTP runtime 请从官方渠道获取并遵守对应许可证。

## License

MIT — 希望能帮你省下我们花掉的那几天。
