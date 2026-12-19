# 01 · Strata 从零上手（P100 专版）

## 1. 先确认硬件前提

```bash
nvidia-smi --query-gpu=name,compute_cap,driver_version,memory.total --format=csv
# 期望: Tesla P100, 6.0, >=575.51, 16384 MiB
```

P100 的 compute capability 是 **6.0(sm_60,Pascal)**。确认:
- 驱动 ≥ 575.51(实测 582.53 可用)
- 引擎**原生包含 sm_60**,不是靠 sm50 PTX JIT(后者慢很多)

## 2. 安装 Strata CLI

从 `github.com/Niko1221/Strata` 的 Releases 下载 Windows 版 CLI。国内网络直连 GitHub 常见 50KB/s 甚至超时,可用 gh-proxy 类镜像。

🔴 **下载后一定要校验 SHA256**。我们遇到过下载中断留下稀疏文件、大小对但内容是空洞的情况(见 [03-pitfalls.md](03-pitfalls.md))。

版本参考(本文写作时):
- CLI `0.2.34`,build `0.1.84`
- 引擎 `strata-q4-lite 0.1.84`,构建 `9ea17bd06309+cuda12.9`

## 3. 准备模型

用现成的 GGUF 即可,Strata 支持 `--model-path` 原地加载,**不用重下、不用转换**。

```
Qwen4-35B-A3B/
  ├─ ...-00001-of-00002.gguf
  ├─ ...-00002-of-00002.gguf
  └─ mmproj-Qwen4-35B-A3B-BF16.gguf   # 开图片才需要
```

## 4. 关键环境变量

```bash
STRATA_EXPERIMENTAL_SM60=1        # P100 sm_60 实验性优化开关,必设
STRATA_DATA_DIR=/your/data/dir    # 可选:自定义数据目录
STRATA_COMPONENTS_DIR=/your/...   # 可选:自定义组件目录
```

## 5. 第一次启动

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

- `--model UD-Q4_K_M`:**必须大写**,否则报 "not a model size Strata knows"
- `--context 1048576`:1M 上下文(模型训练只用 256K,这里是 rope scaling 外推,实验性但实测可用)
- `--vision on`:P100 显存 <24GB 会自动选 CPU 图片读取器,不抢显存
- `--tune skip`:跳过耗时的自动调优,先用默认配置跑起来
- `--access local`:只绑 127.0.0.1;远程访问见 [04-remote.md](04-remote.md)

首次启动会先校验模型文件完整性(机械盘读 20+GB,可能十几分钟),再加载模型(~150s),耐心等。

## 6. 自检清单

启动后用这几条确认一切正常:

```bash
# 健康状态
curl -s http://127.0.0.1:8080/health
# 期望: {"status":"ok","max_context":1048576,"model":"...","images":true,"loaded":true}

# 能力/指标
curl -s http://127.0.0.1:8080/metrics
# 关注: context, kv(int8), kv_resident, drafting, mtp_max

# 模型列表
curl -s http://127.0.0.1:8080/v1/models

# 一次真实请求
curl http://127.0.0.1:8080/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"qwen4-35b-a3b-ud-q4_k_m","messages":[{"role":"user","content":"hello"}],"max_tokens":20,"chat_template_kwargs":{"enable_thinking":false}}'
```

| 检查项 | 期望值 |
|:--|:--|
| `max_context` / `context` | `1048576`(1M) |
| `images` | `true`(开了 vision 时) |
| `loaded` | `true` |
| `kv` / `kv_resident` | `int8` / `32768` |
| `drafting` / `mtp_max` | `mtp` / `3`(开了 MTP 时) |

## 7. 让服务活着:别用后台任务启动

🔴 **最大的稳定性坑**:如果用 agent 的后台任务 / shell `&` 启动,CLI 退出后引擎挂在那个进程组里,任务被清理时会被连带 kill,表现为用户端 `Failed to fetch`,但服务端日志显示请求正常完成。

正确做法:用**独立进程组**启动(见 `scripts/start_strata_detached.py`),让引擎脱离启动它的会话。Windows 上用 `CREATE_NEW_PROCESS_GROUP`,不要加 `DETACHED_PROCESS`(会剥掉 stdio 导致 setup 子进程失败)。

## 8. 下一步

- 想提速:开 MTP → [02-mtp.md](02-mtp.md)
- 遇到奇怪报错:[03-pitfalls.md](03-pitfalls.md)
- 想远程调用:[04-remote.md](04-remote.md)
