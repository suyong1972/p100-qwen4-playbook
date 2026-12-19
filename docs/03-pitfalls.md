# 03 · 踩坑全集（按代价排序）

这一页是整份手册最值钱的部分——每个坑都对应我们真实浪费掉的时间。

## 🔴 坑 1:把 `-cmoe` 当加速参数(InferSSD 路线)

**现象**:decode 只有 4 tok/s,还以为"配置对了"。
**真相**:`-cmoe` = 把 MoE 专家**全钉在 CPU RAM**,decode 只能走 DRAM 带宽(26.6GB/s ÷ ~1.7GB/token ≈ 4 tok/s)。
**正解**:`--defer-experts` + 定制编译让专家进 P100 显存(HBM 732GB/s),实测 16~21 tok/s。
**教训**:参数名带 "cmoe/cache" 不等于加速,先搞清楚数据实际放在哪一层。

## 🔴 坑 2:用 agent 后台任务启动常驻服务

**现象**:用户端 `Failed to fetch` / `network error`,但服务端日志显示请求正常完成。
**真相**:用后台任务启动,CLI 退出后引擎挂在那个进程组里,任务清理时被连带 kill。
**正解**:用独立进程组启动(`CREATE_NEW_PROCESS_GROUP`),脱离启动会话。见 `scripts/start_strata_detached.py`。
**附带坑**:Windows 上不要用 `DETACHED_PROCESS`(剥掉 stdio 导致 setup 子进程失败);用 `shell=True` 调 `.cmd` 会静默失败,要走 python 入口直接调。

## 🔴 坑 3:中断下载的 `.part` 是稀疏文件

**现象**:Strata 引擎包下载中断,续传后大小对(807MB)但 SHA256 失败。
**真相**:中断留下的基础分片中间几十~几百 MB 全是 `0x00` 空洞(抽样对比发现),只有头尾有数据。
**正解**:**Strata 直连中断的 .part 不可信,必须整段重下**。我们的修复脚本 `scripts/download_engine.py` 用镜像 8 线程分段下载 + 每段最多 8 次重试,拼接后校验 SHA256。
**通用教训**:任何"大小对但校验失败"的下载,先怀疑稀疏文件/空洞。

## 🔴 坑 4:`--spec 2` 误判为 MTP 开关

详见 [02-mtp.md](02-mtp.md)。简单说:看到 `drafts accepted 0 of 0` 先查自己有没有真启用,别急着宣布"硬件不支持"。

## 🔴 坑 5:镜像站选择

GitHub 直连在国内常见 50KB/s。我们测过多个 gh-proxy 类镜像,**只有一个稳定可用**(gh-proxy.com),其他(ghproxy.net / ghfast.top / ghproxy.cc / github.moeyy.xyz / hub.gitmirror.com / gh.llkk.cc)当时全部超时。镜像可用性会变,**多测几个再选,并校验 SHA256**。

## 🔴 坑 6:UI 报 "Pictures are off" 但服务端 images:true

**现象**:开了 vision、服务端 `/health` 明明 `images:true`,Web 界面还弹 "This model can't read pictures"。
**真相**:**前端缓存了旧的 health**。前端源码里 `let health = {images:false,...}` 是初始值,`loadHealth()` 只在页面**打开时** fetch 一次 `/health`,之后不轮询。你那个标签页是改配置之前开的,内存里还是 false。
**正解**:关掉标签页重新打开,或 Ctrl+F5 硬刷新 / 无痕窗口。别回头去改服务端配置——它本来就是对的。
**方法论**:UI 报"能力关闭"但服务端显示开启 → 先怀疑前端缓存。区分三层:服务端真实能力 / 前端加载时的快照 / 附件类型判断。

## 🔴 坑 7:传 mp4 报 "Not a text file"

**现象**:传 `xxx.mp4` 想让模型"看视频",报 `Not a text file: xxx.mp4: attach text files (code, notes, logs, data)`。
**真相**:前端 `addFiles()` 只接两类——`image/*` 走图片、其余按文本扩展名/MIME 判断。mp4 两类都不沾,直接拒。Qwen4/Strata **只支持静态图片,不支持视频/音频输入**。
**正解**:先用 ffmpeg 抽帧成图片再传:

```bash
# 每 2 秒抽一帧
ffmpeg -i in.mp4 -vf "fps=1/2" -q:v 2 frame_%03d.jpg
```

前端硬限制:单图 20MB、单文本 512KB,超了会被拒。

## ⚠️ 坑 8:thinking 模式导致超时

**现象**:请求 `network error`,尤其长提示。
**真相**:Qwen4 默认开 thinking,会先输出一大段推理再回答,容易超时。
**正解**:请求体带 `"chat_template_kwargs":{"enable_thinking":false}`。

## ⚠️ 坑 9:时钟读数看错

**现象**:监控里看到 715,以为 SM 被锁频。
**真相**:715 MHz 是 **HBM 显存时钟**(正常规格);SM 负载下是 **1328 MHz**(满血)。
**正解**:看 SM 要读 `clocks.current.sm`:

```bash
nvidia-smi --query-gpu=clocks.current.sm,clocks.current.memory,clocks_throttle_reasons.active --format=csv
```

温度 50~65°C、无 SW/HW thermal slowdown、无 power cap 即为健康。

## ⚠️ 坑 10:P100 长提示 NaN bug

社区 issue 报告:sm_60 上提示词超过约 3074 token 时出 non-finite logits(NaN),0.1.45 正常、0.1.75+ 触发。workaround 是 `--peer-prefill-rows 0` 或 `--layer-split auto`。新版本是否修复需自行验证。**1M context 场景务必实测长提示**,别只看短测数据。
