#!/usr/bin/env python3
"""带断点续传 + 段级重试的通用分段下载器（修复稀疏文件坑）。

问题背景：
    下载中断后留下的 .part 可能是稀疏文件——大小看起来对，但中间是 0x00 空洞，
    导致拼接后 SHA256 失败。本脚本对每个分段：
      1. 检查已有字节数；不足则从断点续传
      2. 每段最多重试 N 次（不是单遍、超时即弃）
      3. 全部拼接后校验总大小和 SHA256

用法：
    python download_engine.py --url URL --out FILE --total BYTES \
        --sha256 HEX [--threads 8] [--seg-mb 8] [--work-dir DIR]

例：
    python download_engine.py \
      --url "https://example.com/model.tar.gz" \
      --out ./model.tar.gz \
      --total 807132095 \
      --sha256 631f1f60... \
      --threads 8
"""
import argparse
import hashlib
import os
import shutil
import threading
import time
import urllib.request


def log(m):
    print(f"[{time.strftime('%F %T')}] {m}", flush=True)


def dl_range(url, start, end, path, idx, retries=8):
    want = end - start + 1
    for attempt in range(1, retries + 1):
        existing = os.path.getsize(path) if os.path.exists(path) else 0
        if existing >= want:
            return want
        req = urllib.request.Request(url)
        req.add_header("Range", f"bytes={start + existing}-{end}")
        req.add_header("User-Agent", "Mozilla/5.0")
        try:
            with urllib.request.urlopen(req, timeout=60) as r, open(path, "ab") as f:
                while True:
                    buf = r.read(1 << 20)
                    if not buf:
                        break
                    f.write(buf)
        except Exception as e:
            log(f"  seg {idx} 第{attempt}次: {e}")
        got = os.path.getsize(path) if os.path.exists(path) else 0
        if got >= want:
            return got
        time.sleep(1)
    return os.path.getsize(path) if os.path.exists(path) else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--total", type=int, required=True, help="文件总字节数")
    ap.add_argument("--sha256", default="", help="期望 SHA256（留空则只校验大小）")
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--seg-mb", type=int, default=8)
    ap.add_argument("--work-dir", default="./dl_parts")
    args = ap.parse_args()

    seg = args.seg_mb * 1024 * 1024
    os.makedirs(args.work_dir, exist_ok=True)

    segs = []
    i = 0
    s = 0
    while s < args.total:
        e = min(s + seg - 1, args.total - 1)
        segs.append((i, s, e))
        i += 1
        s += seg

    log(f"开始下载: 段数={len(segs)} 总字节={args.total} 线程={args.threads}")

    cursor = [0]
    lock = threading.Lock()
    results = [None] * len(segs)

    def worker():
        while True:
            with lock:
                if cursor[0] >= len(segs):
                    return
                idx, s, e = segs[cursor[0]]
                cursor[0] += 1
            path = os.path.join(args.work_dir, f"seg{idx:04d}.part")
            got = dl_range(args.url, s, e, path, idx)
            results[idx] = got >= (e - s + 1)

    ths = [threading.Thread(target=worker, daemon=True) for _ in range(args.threads)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()

    if not all(results):
        log("有分段未完成，可重跑本脚本续传")
        raise SystemExit(1)

    log("全部分段完成，拼接中...")
    with open(args.out, "wb") as out:
        for idx, _, _ in segs:
            with open(os.path.join(args.work_dir, f"seg{idx:04d}.part"), "rb") as f:
                shutil.copyfileobj(f, out)

    size = os.path.getsize(args.out)
    log(f"拼接完成 size={size} (期望 {args.total})")
    if size != args.total:
        log("大小不符")
        raise SystemExit(1)

    if args.sha256:
        h = hashlib.sha256()
        with open(args.out, "rb") as f:
            for chunk in iter(lambda: f.read(4 << 20), b""):
                h.update(chunk)
        log(f"SHA256={h.hexdigest()}")
        if h.hexdigest().lower() != args.sha256.lower():
            log(f"校验失败，期望 {args.sha256}")
            raise SystemExit(1)
        log("SHA256 校验通过 ✓")

    log("完成。确认无误后可删除 --work-dir 分段目录。")


if __name__ == "__main__":
    main()
