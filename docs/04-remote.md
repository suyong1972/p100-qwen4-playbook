# 04 · 远程调用 Strata

## 问题

Strata 默认 `--access local`,只监听 `127.0.0.1:8080`,其他设备连不上。

## 两条路

### 路线 A:改成监听 LAN(需要管理员权限)

```bash
strata launch ... --access lan --no-api-key
```

- `--access lan` 会让 Strata 绑到 `0.0.0.0`
- 不加 `--no-api-key` 的话 Strata 会自动生成 key,用 `strata launch --show-key` 查看
- ⚠️ 需要能结束当前 Strata 进程(在 Services 会话里可能需要管理员权限);而且重启会中断服务、重新加载模型

### 路线 B:零侵入 TCP 端口转发(推荐)

**不动 Strata 进程、不改配置、不占显存**,起一个纯 TCP 代理把某个端口转发到 8080:

```
其他设备 ──> 0.0.0.0:18080 ──[TCP 代理]──> 127.0.0.1:8080
```

用 `scripts/strata_tcp_proxy.py`(双向 pipe,支持 SSE 流式输出和 HTTP keep-alive):

```bash
python scripts/strata_tcp_proxy.py --listen 0.0.0.0 --listen-port 18080 \
  --target 127.0.0.1 --target-port 8080
```

配合 `scripts/start_detached.py` 用独立进程组启动,避免被会话回收。

优点:
- 完全不碰正在跑的服务,codex/其他工具调好的配置原封不动
- 不需要管理员权限(18080 是普通端口)
- 代理是纯 Python 标准库,无依赖

## 远程调用参数

假设 Windows 主机内网 IP 是 `<WIN_HOST_IP>`(请替换成你自己的):

| 参数 | 值 |
|:--|:--|
| Base URL | `http://<WIN_HOST_IP>:18080/v1` |
| 端点 | `/v1/chat/completions`、`/v1/models`、`/health` |
| model | `qwen4-35b-a3b-ud-q4_k_m` |
| API key | 无(`api_key:false` 时不用传) |
| 🔴 必带 | `"chat_template_kwargs":{"enable_thinking":false}` |

```bash
curl http://<WIN_HOST_IP>:18080/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "qwen4-35b-a3b-ud-q4_k_m",
    "messages": [{"role":"user","content":"写一篇关于秋天的短文"}],
    "max_tokens": 200,
    "chat_template_kwargs": {"enable_thinking": false}
  }'
```

Python(OpenAI SDK):

```python
from openai import OpenAI
client = OpenAI(base_url="http://<WIN_HOST_IP>:18080/v1", api_key="not-needed")
r = client.chat.completions.create(
    model="qwen4-35b-a3b-ud-q4_k_m",
    messages=[{"role":"user","content":"写一篇关于秋天的短文"}],
    max_tokens=200,
    extra_body={"chat_template_kwargs": {"enable_thinking": False}},
)
print(r.choices[0].message.content)
```

带图片(vision 已开,走 CPU 编码):

```python
r = client.chat.completions.create(
    model="qwen4-35b-a3b-ud-q4_k_m",
    messages=[{"role":"user","content":[
        {"type":"text","text":"描述这张图片"},
        {"type":"image_url","image_url":{"url":"data:image/png;base64,<BASE64>"}}
    ]}],
    max_tokens=300,
    extra_body={"chat_template_kwargs":{"enable_thinking":False}},
)
```

## 连通性验证顺序

1. 本机 `curl http://127.0.0.1:18080/health` —— 代理本身活着
2. 本机 `curl http://<WIN_HOST_IP>:18080/health` —— 绑定到了网卡
3. 另一台设备 `curl http://<WIN_HOST_IP>:18080/health` —— 防火墙放行

第 3 步不通通常是 Windows 防火墙入站规则没放行 18080。某些环境本机到本机不经过防火墙,所以**必须从另一台设备实测**才算数。
