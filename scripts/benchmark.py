#!/usr/bin/env python3
"""Strata 压测脚本（脱敏版）——测单请求 decode 峰值 / 并发吞吐 / 长上下文 prefill。

用法：
    python benchmark.py --url http://127.0.0.1:8080 --model qwen4-35b-a3b-ud-iq4_xs

数据直接取 API timings 字段，与前端测速页口径一致。
⚠️ 并发不要超过 8：16 并发会导致 Strata 请求堆积并崩溃。
"""
import argparse
import json
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

SHORT = "请从1数到100，每个数后面跟一个'好'字。"
MEDIUM = "请详细解释牛顿三大运动定律，每条定律给出两个生活中的例子，并说明其数学表达式。"
LONG = ("请深入分析以下主题并给出结构化回答：\n"
        + "人工智能在大模型时代的技术演进路线。\n" * 400)


def call(url, model, prompt, max_tokens):
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    req = urllib.request.Request(
        url + "/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=900) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"err": repr(e), "wall": time.time() - t0}
    tm = body.get("timings", {})
    d, a = tm.get("draft_n", 0), tm.get("draft_n_accepted", 0)
    return {
        "wall": time.time() - t0,
        "gen_n": tm.get("predicted_n", 0),
        "decode": tm.get("predicted_per_second", 0),
        "prefill": tm.get("prompt_per_second", 0),
        "mtp": f"{a}/{d}={a/d*100:.0f}%" if d else "n/a",
    }


def fmt(r):
    if "err" in r:
        return f"ERROR {r['err']} ({r['wall']:.1f}s)"
    return (f"decode={r['decode']:6.1f} tok/s  prefill={r['prefill']:6.1f} tok/s  "
            f"out={r['gen_n']:4d}  wall={r['wall']:6.1f}s  MTP {r['mtp']}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8080")
    ap.add_argument("--model", default="qwen4-35b-a3b-ud-iq4_xs")
    args = ap.parse_args()

    print(f"target={args.url}  model={args.model}\n")
    print("== warmup ==")
    print(fmt(call(args.url, args.model, SHORT, 64)))

    print("\n== 单请求 decode 峰值 (5 x 512 tokens) ==")
    dec = []
    for i in range(5):
        r = call(args.url, args.model, MEDIUM, 512)
        print(f"  #{i+1} {fmt(r)}")
        if "decode" in r:
            dec.append(r["decode"])
    if dec:
        print(f"  >>> 峰值 {max(dec):.1f} | 均值 {sum(dec)/len(dec):.1f} | 最低 {min(dec):.1f} tok/s")

    for n in (2, 4, 8):
        print(f"\n== 并发 {n} x 256 tokens ==")
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=n) as ex:
            futures = [ex.submit(call, args.url, args.model,
                                 MEDIUM if j % 2 == 0 else SHORT, 256)
                       for j in range(n)]
            rs = [f.result() for f in as_completed(futures)]
        wall = time.time() - t0
        ok = [r for r in rs if "decode" in r]
        total = sum(r["gen_n"] for r in ok)
        print(f"  总耗时 {wall:.1f}s  总生成 {total} tok  系统吞吐 {total/wall:.1f} tok/s")

    print("\n== 长上下文 prefill (~20k tokens) ==")
    print(fmt(call(args.url, args.model, LONG, 64)))
    print("\n完成。")


if __name__ == "__main__":
    main()
