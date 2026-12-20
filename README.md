# Tesla P100 跑 Qwen4-35B-A3B 实战手册

> 一份写给同样手持 **Tesla P100 16GB** 朋友的经验包。目标只有一个：**少走弯路**。
> 全部数据来自 2026-12-19 的真实 A/B 实测,不是理论推测。

## 这份手册解决什么问题

P100 是 sm_60(Pascal),没有 AVX512、没有 BF16、显存只有 16GB。跑 35B 级别的 MoE 模型(Qwen4-35B-A3B,激活 3B)时,网上大部分教程都过时或不适用。我们踩过的坑包括:

- 把 `-cmoe` 当成"加速参数",结果 decode 只有 **4 tok/s**
- 花几天自编译 InferSSD,最后发现官方 Strata 引擎**更快且免编译**
- 以为 MTP 投机解码对 P100 是负优化,实测发现它才是**最大提速杠杆(44→60+ tok/s)**
- 图片能力开了却一直提示 "Pictures are off" ——其实是**前端缓存**不是服务端

这份手册把两条路线都写清楚,并给出**推荐配置 + 自检清单**。

## 结论先行(2026-12-19 定案)

| 路线 | Decode 实测 | 是否推荐 | 适合谁 |
|:--|:--|:--|:--|
| **Strata + MTP(官方引擎)** | **53~60+ tok/s**(峰值) | 🟢 **首选** | 绝大多数 P100 玩家 |
| Strata 无 MTP | 44.2 tok/s | 🟢 开箱基线 | 先跑通再优化 |
| InferSSD 自编译 sm60 | 20~21 tok/s | ⚠️ 备选 | 想深度定制/学习底层 |

**同模型 / 同 P100 / 同 1M context 的 A/B:Strata 约为 InferSSD 的 2~3 倍速度,而且用官方引擎、不用自己编译。** 如果你只想快速用起来,直接看 [Strata 快速上手](#strata-快速上手),其余章节是排障和原理。

## 环境基线

- GPU: Tesla P100-PCIE-16GB(sm_60),驱动 582.53,CUDA 12 引擎
- CPU: Xeon E5-2673 v3(12C24T,AVX-2,**无 AVX512**)
- 模型: `Qwen4-35B-A3B-UD-Q4_K_M`(Q4_K_M,两分片)
- 上下文: **1,048,576**(1M,已实测可用)
- 系统: Windows 11

> ⚠️ P100 sm_60 是 Pascal,很多新引擎默认只编译到 sm_80+ 或用 PTX JIT,必须确认引擎**原生包含 sm_60**,否则性能会差一大截。

## Strata 快速上手

Strata(Niko1221 开源,MIT)官方维护者手里就有 P100,专门做了 sm_60 适配。

### 1. 安装 CLI

按官方仓库 `Niko1221/Strata` 的 release 安装。国内网络直连 GitHub 很慢(实测 ~50KB/s),可用 gh-proxy 类镜像;**下载任何压缩包后务必校验 SHA256**。

### 2. 准备引擎(关键环境变量)

P100 走 CUDA12 专用引擎,必须设置:

```bash
STRATA_EXPERIMENTAL_SM60=1
```

引擎组件 `strata-q4-lite 0.1.84`(构建含 `sm_60`)。P100 默认会打开 7 项调度优化开关:`ADAPT_NOWAIT ADAPT_LAG SIDE_MIXER FUSE_WAIT B6_MMVQ_ROWS FUSE_DECODE GR_UP75`。

### 3. 原地加载模型(不用重下)

```bash
strata launch \
  --model UD-Q4_K_M \
  --model-path /path/to/Qwen4-35B-A3B \
  --context 1048576 \
  --vision on \
  --port 8080 \
  --tune skip \
  --access local \
  --yes --no-tui
```

🔴 **必须带 `--model UD-Q4_K_M`(大写)**,否则报 "not a model size Strata knows"。
🔴 **不要用 agent 后台任务启动常驻服务**——CLI 退出后引擎会挂在任务进程组里被回收,表现为 `Failed to fetch`。用独立进程组脚本(见 `scripts/start_strata_detached.py`)。

### 4. 打开 MTP(最大的提速杠杆)

MTP 是 Qwen4 自带的 draft layer,投机解码,实测能把 44 tok/s 拉到 53~60+ tok/s。

配置键(写入 Strata 的 launch JSON):

```json
{
  "drafting": "mtp",
  "qwen4_mtp": "/path/to/Qwen4-35B-A3B/mtp-rt",
  "qwen4_mtp_mode": "on",
  "qwen4_mtp_spec": 3
}
```

引擎实收参数:`--mtp <mtp-rt> --spec 3 --spec-min-p 0.5`

🔴 **两个致命坑**(我们在这里栽过跟头):

1. **`--spec 2` 不是 MTP 开关**。Strata 原生 pack 即使纯 decode 也要 `--spec 2`;真正启用 MTP 必须设 `qwen4_mtp` 或传 `--mtp`。
2. 看到 `drafts accepted 0 of 0` 时,**先检查自己有没有真的启用**,不要急着推断"硬件不支持"。我们曾据此错误宣布"MTP 对 P100 是负优化",被实测打脸。

验证 MTP 真的在工作:

```bash
curl -s http://127.0.0.1:8080/metrics | grep -i drafting
# 应看到 drafting:"mtp"、mtp_max:3
# 引擎日志应有 "draft layer loaded" 和 "drafts accepted 33 of 34" 之类
```

MTP runtime 取自官方 `tools/mtp_fetch.py`(ModelScope 镜像),`mtp_pack.py`/`mtp_rt.py` 打包成 `dense.bin` + `experts.bin`,逐 tensor SHA256 校验。详见 [docs/02-mtp.md](docs/02-mtp.md)。

### 5. 开图片(可选)

```json
{
  "ui_vision_enabled": true,
  "vision": { "gpu": false, "max_tokens": 300, "threads": 12 }
}
```

P100 16GB 显存不够跑视觉编码器,`gpu:false` 让它走 CPU(12 线程),不占显存。

🔴 **改配置后必须卸载并重新加载模型**,运行中的引擎不会热应用。桌面端加载模型时可能把 UI 默认值写回配置,改完用 `findstr` 核对 `drafting`/`qwen4_mtp`/`ui_vision_enabled` 三键。

## 调用示例

```bash
curl http://127.0.0.1:8080/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "qwen4-35b-a3b-ud-q4_k_m",
    "messages": [{"role":"user","content":"写一篇关于秋天的短文"}],
    "max_tokens": 200,
    "chat_template_kwargs": {"enable_thinking": false}
  }'
```

🔴 **`chat_template_kwargs:{"enable_thinking":false}` 强烈建议带上**。Qwen4 默认开 thinking,长提示会跑到超时,表现为 `network error`。

## 文档索引

| 文档 | 内容 |
|:--|:--|
| [01-getting-started.md](docs/01-getting-started.md) | 安装、引擎、模型、启动的完整步骤与自检 |
| [02-mtp.md](docs/02-mtp.md) | MTP 原理、runtime 生成、配置、验证、纠错复盘 |
| [03-pitfalls.md](docs/03-pitfalls.md) | 踩坑全集:-cmoe、稀疏文件、进程回收、前端缓存、视频误判 |
| [04-remote.md](docs/04-remote.md) | 远程调用：端口转发方案与完整参数 |
| [05-inferssd-legacy.md](docs/05-inferssd-legacy.md) | InferSSD 自编译路线(备选,含 sm60 编译参数) |
| [06-iq4xs-benchmark.md](docs/06-iq4xs-benchmark.md) | 🆕 IQ4_XS 部署与速度实测(常规 60~70、峰值~90 tok/s,含并发拐点) |

## 脚本

| 脚本 | 用途 |
|:--|:--|
| `scripts/start_strata_detached.py` | 以独立进程组启动 Strata,避免被回收 |
| `scripts/strata_tcp_proxy.py` | 零侵入 TCP 端口转发(远程调用用) |
| `scripts/download_engine.py` | 修复稀疏文件坑的引擎分段下载器 |
| `scripts/benchmark.py` | 🆕 压测脚本:单请求峰值 / 并发吞吐 / 长上下文(并发上限 8) |

脚本中的路径已全部改为环境变量 / 命令行参数,无个人路径、内网 IP 或账号信息。

## 实测数据速查

| 场景 | 速度 |
|:--|:--|
| Strata 无 MTP,短提示 | Decode **44.2 tok/s**,Prefill **144 tok/s** |
| Strata + MTP,短/正式回答 | 稳定 **40~53 tok/s**,峰值 **53~60+** |
| **IQ4_XS + MTP,常规** | **60~70 tok/s**(比 Q4_K_M 快约 50%) |
| **IQ4_XS + MTP,峰值** | **~90 tok/s**(MTP 接受率 100%) |
| Strata 无 MTP,超长 thinking 整轮均值 | ~31.7 tok/s |
| InferSSD 自编译 sm60 | 20~21 tok/s |
| `-cmoe`(错误配置) | ~4 tok/s |
| 并发 16(危险) | 🚨 总吞吐掉到 35 tok/s,服务崩溃 |

> 速度受回答阶段影响明显。比较配置时必须**固定提示、上下文长度和回答阶段**,否则数据不可比。

## 免责声明

- 本文是个人实测经验分享,不是官方文档;Strata/模型的行为可能随版本变化。
- 文中模型权重、MTP runtime 请从官方渠道获取并遵守对应许可证。
- P100 sm_60 上跑 1M context 和长提示仍有实验性风险(社区曾报告长提示 NaN bug),生产使用请自行充分测试。

## License

MIT — 希望能帮你省下我们花掉的那几天。
