# 05 · InferSSD 自编译路线（备选 / 历史）

> 这条路线我们跑通了(20~21 tok/s),但后来 Strata 官方引擎在同样硬件上跑出 44~60+ tok/s 且免编译,所以**不推荐作为首选**。留在手册里供想理解底层或深度定制的朋友参考。

## 这条路线解决什么问题

官方 InferSSD 包没有 sm60 的"专家进显存弹性层"支持,P100 上要么专家全在 CPU RAM(4 tok/s),要么装不下。所以需要自己编译一份带 P100 特化补丁的引擎。

## 三个决定性要素

### 1. 定制编译

用 llama.cpp / InferSSD 源码,关键 CMake 参数:

```
-DGGML_CUDA_ARCHITECTURES=60-real
-DGGML_CUDA_SSD_VRAM_TIER=ON
-DGGML_CUDA_COMPRESSION_MODE=speed
-DLLAMA_SSD_STORE=ON
```

`60-real` 表示真 sm60 机器码,不是 PTX JIT。

### 2. 环境变量预锁显存专家槽

```
INFERSSD_HOST_PRELOCK_SLOTS=4096
```

启动前预锁,避免 decode 阶段 `decode_grow` 弹性扩容到 ~6160 slot 时死锁(表现为卡住不动)。

### 3. 手写 settings 策略表

用实测标定过的 settings(DRAM 带宽、CPU 固定开销、IO CPU 绑核),比引擎自动标定的更可靠。自动标定在探测失败时可能进死循环。

## 启动参数核心

```
-ngl 99 -c 1048576 -b 4096 -ub 512 -fa on -ctk q4_0 -ctv q4_0 -t 12 -tb 23 -np 1
--defer-experts --ctx-checkpoints 1 --ssd-vram-reserve-mib 256
--spec-type draft-mtp --spec-draft-n-max 2 --spec-draft-n-min 1 --spec-draft-type-k/v q4_0
--mmap --no-repack --fit off --no-warmup
```

**绝对不要**:
- `-cmoe`(4 tok/s 元凶,见 [03-pitfalls.md](03-pitfalls.md))
- `-nkvo`(与 `-fa on` 冲突,initializing slots 阶段 0xC0000005 崩溃)

## 速度归因(重要认知)

decode 瓶颈取决于**专家在哪算**:

| 专家位置 | 带宽 | 实测速度 |
|:--|:--|:--|
| CPU RAM(`-cmoe`) | DRAM 26.6 GB/s | ~4 tok/s |
| P100 显存(`--defer-experts` + 定制编译) | HBM 732 GB/s | 16~21 tok/s |

判断是否正确加载专家进显存,看日志:
- ✅ `vram_experts=64~87/层`、`ssd_experts=0`、`ssd_read_us=0`、GPU 69~83%
- ❌ `ssd_experts>0` 或 `ssd_read_us` 很大 = 专家在走盘,会慢

## 为什么最终选了 Strata

| 维度 | InferSSD 自编译 | Strata |
|:--|:--|:--|
| 速度 | 20~21 tok/s | 44~60+ tok/s |
| 编译 | 需要(VS Build Tools + CUDA + LLVM) | 不用 |
| 维护 | 自己维护补丁和 settings | 官方维护者有 P100,原生支持 |
| 上手时间 | 数天 | 数十分钟 |

除非你有特定需求要改底层,否则直接从 Strata 开始。
